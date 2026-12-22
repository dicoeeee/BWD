"""One stdio ACP connection per delivery; the iCode session survives connections."""

import asyncio
import json
import os
import signal
from pathlib import Path
from typing import Any

from bwd.ports.discussion_agent import (
    DiscussionAgentError,
    DiscussionAnswer,
    DiscussionPrompt,
    DiscussionReceipt,
)


class PeerError(RuntimeError):
    pass


class Connection:
    def __init__(self, proc: asyncio.subprocess.Process):
        self.proc = proc
        self.sequence = 0

    async def send(self, value: dict[str, Any]) -> None:
        assert self.proc.stdin
        self.proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", **value}, ensure_ascii=False).encode() + b"\n"
        )
        await self.proc.stdin.drain()

    async def request(
        self, method: str, params: dict[str, Any], *, collect: str | None = None
    ) -> tuple[dict[str, Any], str]:
        self.sequence += 1
        await self.send({"id": self.sequence, "method": method, "params": params})
        chunks: list[str] = []
        length = 0
        assert self.proc.stdout
        while line := await self.proc.stdout.readline():
            frame = json.loads(line)
            if "method" not in frame and frame.get("id") == self.sequence:
                if "error" in frame or not isinstance(frame.get("result"), dict):
                    error = frame.get("error") or {}
                    detail = error.get("data")
                    if isinstance(detail, dict) and detail.get("kind") == "quota_exhausted":
                        raise DiscussionAgentError(
                            "iCode 模型额度不足。请核对模型配置或补充额度后重试。"
                        )
                    raise PeerError("iCode rejected " + method)
                return frame["result"], "".join(chunks)
            if "id" in frame and "method" in frame:
                if frame["method"] == "session/request_permission":
                    await self.send(
                        {"id": frame["id"], "result": {"outcome": {"outcome": "cancelled"}}}
                    )
                else:
                    await self.send(
                        {
                            "id": frame["id"],
                            "error": {"code": -32601, "message": "Capability unavailable"},
                        }
                    )
            if collect and frame.get("method") == "session/update":
                event = frame.get("params", {})
                update = event.get("update", {})
                if (
                    event.get("sessionId") == collect
                    and update.get("sessionUpdate") == "agent_message_chunk"
                ):
                    content = update.get("content", {})
                    if content.get("type") == "text":
                        chunk = str(content["text"])
                        length += len(chunk)
                        if length > 100000:
                            raise ValueError("Response too large")
                        chunks.append(chunk)
        raise PeerError("iCode disconnected")


class IcodeDiscussion:
    def __init__(self, executable: str, profile: str, timeout: int, model: str | None = None):
        self.executable, self.profile, self.timeout = executable, profile, timeout
        self.model = model

    def run(
        self, workspace: str, external_id: str | None, prompt: DiscussionPrompt
    ) -> DiscussionReceipt:
        return asyncio.run(self._run(workspace, external_id, prompt))

    async def _run(
        self, workspace: str, external_id: str | None, prompt: DiscussionPrompt
    ) -> DiscussionReceipt:
        proc = await asyncio.create_subprocess_exec(
            self.executable,
            "acp",
            "--agent",
            self.profile,
            "--approval",
            "manual",
            "-C",
            workspace,
            cwd=workspace,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
            limit=2**20,
        )
        try:
            async with asyncio.timeout(self.timeout):
                conn = Connection(proc)
                await conn.request(
                    "initialize",
                    {
                        "protocolVersion": 1,
                        "clientCapabilities": {},
                        "clientInfo": {"name": "bwd", "version": "1"},
                    },
                )
                scope = {"cwd": str(Path(workspace).resolve()), "mcpServers": []}
                sid = external_id
                resumed = False
                if sid:
                    try:
                        await conn.request("session/load", scope | {"sessionId": sid})
                        resumed = True
                    except PeerError:
                        sid = None
                if not sid:
                    new, _ = await conn.request("session/new", scope)
                    sid = new.get("sessionId")
                if not isinstance(sid, str) or not sid:
                    raise PeerError("Missing iCode session")
                if self.model:
                    await conn.request(
                        "session/set_model", {"sessionId": sid, "modelId": self.model}
                    )
                runtime, _ = await conn.request("_chrys/session_runtime", {"sessionId": sid})
                details = runtime.get("runtimeDetails", {})
                if (
                    runtime.get("agentProfile") != self.profile
                    or not isinstance(details.get("builtin_tools"), dict)
                    or set(details["builtin_tools"]) - {"sleep"}
                    or set(details.get("context_tools", []))
                    - {"compress_context", "recall_context", "list_compressed_contexts"}
                    or any(
                        details.get(k)
                        for k in (
                            "mcp_tools",
                            "sub_agent_tools",
                            "extensions",
                            "memory_sources",
                            "skill_sources",
                            "skill_details",
                            "hook_sources",
                            "web_search_providers",
                        )
                    )
                ):
                    raise PeerError("研判需要仅阅读 BWD 材料的专用 Agent 配置")
                if self.model and runtime.get("modelProfileId") != self.model:
                    raise PeerError("iCode did not activate the requested model")
                payload = prompt.model_dump(mode="json")
                if resumed:
                    payload.pop("history")
                contract = {
                    "instruction": (
                        "用中文直接回答总工。区分证据、人工约束和推断。只输出符合 schema 的 JSON。"
                        "citations 只能引用本消息 evidence 的 ref。仅 draft 轮次提供 edits，"
                        "before 必须只出现于对应文件的一处，after 满足已记录的兼容条件。"
                        "其他轮次 edits 为空。不得调用工具。"
                    ),
                    "schema": DiscussionAnswer.model_json_schema(),
                    "request": payload,
                }
                end, reply = await conn.request(
                    "session/prompt",
                    {
                        "sessionId": sid,
                        "prompt": [
                            {"type": "text", "text": json.dumps(contract, ensure_ascii=False)}
                        ],
                    },
                    collect=sid,
                )
                if end.get("stopReason") != "end_turn":
                    raise PeerError("iCode prompt interrupted")
                content = reply.strip()
                if content.startswith("```") and content.endswith("```"):
                    content = content.partition("\n")[2][:-3].strip()
                return DiscussionReceipt(
                    model_name=details.get("model", {}).get("name")
                    or runtime.get("modelProfileId"),
                    external_id=sid,
                    continuity="resumed" if resumed else "rebuilt" if external_id else "new",
                    answer=DiscussionAnswer.model_validate_json(content),
                )
        finally:
            if proc.stdin:
                proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except TimeoutError:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await proc.wait()
