"""Headless icode. Tasks and context stay in a worker-local temporary directory."""

import json
import os
import shutil
import signal
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, get_args

from bwd.adapters.git import commit_sha
from bwd.adapters.local_agent.validation import parse_output, validate
from bwd.adapters.local_agent.worktree import checkout, collect_diff, guard_source, protected_files
from bwd.ports.agent_runtime import AgentDiffResult, TaskKind

_DIFF_SCHEMA = {
    "type": "object",
    "required": ["modified_files"],
    "additionalProperties": False,
    "properties": {
        "modified_files": {"type": "array", "uniqueItems": True, "items": {"type": "string"}}
    },
}


class IcodeAdapter:
    def __init__(self, executable: str, agent: str) -> None:
        self.executable = executable
        self.agent = agent

    def _run(self, worktree: Path, task: dict[str, Any], timeout: int) -> dict[str, Any]:
        if timeout <= 0:
            raise ValueError("Timeout must be positive")
        task["instruction"] = "Return only a JSON object matching output_schema."
        with TemporaryDirectory() as tmp:
            prompt = Path(tmp) / "task.json"
            prompt.write_text(json.dumps(task, ensure_ascii=False, allow_nan=False))
            command = [
                self.executable,
                "run",
                "--agent",
                self.agent,
                "--workdir",
                str(worktree),
                "--json",
                "--task",
                str(prompt),
            ]
            with subprocess.Popen(
                command,
                cwd=worktree,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            ) as process:
                try:
                    output, _ = process.communicate(timeout=timeout)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.communicate()
                    raise TimeoutError("icode task timed out") from None
                if process.returncode:
                    raise RuntimeError(f"icode failed with exit code {process.returncode}")
        return validate(parse_output(output.decode("utf-8")), task["output_schema"])

    def run_structured_task(
        self,
        task_kind: TaskKind,
        prompt: str,
        context_files: list[Path],
        output_schema: dict[str, Any],
        timeout_sec: int = 120,
    ) -> dict[str, Any]:
        if task_kind not in get_args(TaskKind):
            raise ValueError("Unknown structured task")
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = []
            for i, file in enumerate(context_files):
                if not file.is_file() or file.is_symlink():
                    raise ValueError("Expected a regular context file")
                dest = root / str(i) / file.name
                dest.parent.mkdir()
                shutil.copyfile(file, dest)
                paths.append(dest.relative_to(root).as_posix())
            return self._run(
                root,
                {
                    "task_kind": task_kind,
                    "prompt": prompt,
                    "context_files": paths,
                    "output_schema": output_schema,
                },
                timeout_sec,
            )

    def generate_git_diff(
        self,
        repo_worktree: Path,
        prompt: str,
        allowed_paths: list[str],
        timeout_sec: int = 300,
    ) -> AgentDiffResult:
        with checkout(repo_worktree, allowed_paths) as tree:
            head = commit_sha(tree, "HEAD")
            before = protected_files(tree, allowed_paths)
            task = {
                "task_kind": "generate_git_diff",
                "prompt": prompt,
                "constraints": "Edit only allowed_paths. Leave changes uncommitted. "
                "Report all changed paths relative to the workdir.",
                "allowed_paths": allowed_paths,
                "output_schema": _DIFF_SCHEMA,
            }
            with guard_source(repo_worktree):
                result = self._run(tree, task, timeout_sec)
            if protected_files(tree, allowed_paths) != before:
                raise ValueError("Agent changed files outside allowed_paths")
            return collect_diff(tree, head, allowed_paths, result["modified_files"])
