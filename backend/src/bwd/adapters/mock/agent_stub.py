"""Deterministic offline responses with the same validation as the local bridge."""

import json
from pathlib import Path
from typing import Any, get_args

from bwd.adapters.git import commit_sha
from bwd.adapters.local_agent.validation import validate
from bwd.adapters.local_agent.worktree import checkout, collect_diff
from bwd.ports.agent_runtime import AgentDiffResult, TaskKind


def _example(schema: dict[str, Any], root: dict[str, Any], text: str) -> Any:
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            raise ValueError("Expected a local schema reference")
        target = root
        for key in ref[2:].split("/"):
            target = target[key]
        return _example(target, root, text)
    for key in ("const", "default"):
        if key in schema:
            return schema[key]
    for key in ("examples", "enum"):
        if schema.get(key):
            return schema[key][0]
    for key in ("anyOf", "oneOf"):
        if key in schema:
            return _example(schema[key][0], root, text)
    kind = schema.get("type", "object")
    if kind == "object":
        return {
            key: _example(value, root, text) for key, value in schema.get("properties", {}).items()
        }
    if kind == "array":
        return [_example(schema["items"], root, text) for _ in range(schema.get("minItems", 0))]
    if kind == "string":
        return text.ljust(schema.get("minLength", 0), ".")[: schema.get("maxLength")]
    if kind in ("integer", "number"):
        return schema.get("minimum", 0)
    if kind == "boolean":
        return False
    return None


def _workbench_example(
    kind: TaskKind, prompt: str, schema: dict[str, Any]
) -> dict[str, Any] | None:
    # The enterprise bridge consumes the same JSON prompt and validates the same schema.
    if kind == "pattern_match" and schema.get("title") == "Match":
        data = json.loads(prompt)
        card, candidate = data["card"], data["candidate"]
        same = card["fingerprint"] == candidate["fingerprint"]
        if "root_cause" in candidate:
            same = same and card["root_cause"] == candidate["root_cause"]
        return {"same_fix": same}
    if kind != "attribution" or schema.get("title") != "Conclusion":
        return None
    task = json.loads(prompt)["task"]
    tags = task["signal_tags"]
    cause, layer, target = "工具链与仓库声明的版本不兼容", "bwd_knowledge", "记录报错与版本对照"
    kind_name, verdict = "knowledge_gap", "repair_failed"
    if task["confirmed_violation"]:
        cause, layer, target = "候选改动违反验证约束", "generic_skill", "保留原验证强度"
        kind_name, verdict = "non_compliance", "compliance_violation"
    elif "MANIFEST_ERROR" in tags:
        cause, layer, target = "候选改动缺少有效的产物清单", "enterprise_output", "校验清单完整性"
        kind_name = "enterprise_output_spec_defect"
    elif any(tag.startswith("LOCAL_PASS_OUTER_FAIL@") for tag in tags):
        cause, layer, target = "本地验证遗漏外层构建条件", "generic_skill", "核对内外层验证条件"
        kind_name = "rule_defect"
    elif "POLICY_EXPECTED_HANDOFF" in tags:
        verdict = "valid_handoff"
    elif set(tags) == {"SINGLE_ROUND_CLEAN_PASS"}:
        layer = "generic_skill"
        if task.get("clean_pass_role") == "efficiency":
            cause, target = "本轮干净通过，耗时或 Token 用量处于同周高位", "核对可精简的验证步骤"
            kind_name, verdict = "cost_redundancy", "efficiency_issue"
        else:
            cause, target = "单轮修复通过外层验证", "作为同周成本对照"
            kind_name = verdict = "clean_pass_control"
    return {
        "disposition_verdict": verdict,
        "attribution_type": kind_name,
        "root_cause": cause,
        "failed_step": None if verdict == "clean_pass_control" else "验证与处理结果",
        "correct_approach": target,
        "outer_verify_gap": target if kind_name == "rule_defect" else None,
        "improvement_target": {"layer": layer, "location": "验证章节", "description": target},
        "confidence": "medium" if task["error_fingerprint"] else "low",
    }


def _write_proposal(path: Path, prompt: str) -> None:
    try:
        task = json.loads(prompt)
    except ValueError:
        task = None
    if not isinstance(task, dict) or task.get("task") != "workbench_git_diff":
        with path.open("a") as dest:
            dest.write(prompt + "\n")
        return
    reason = task["reason"]
    if path.name == "SKILL.md" and "确认构建工具" in path.read_text():
        path.write_text(path.read_text().replace("确认构建工具", "核对构建工具", 1))
        return
    if path.suffix != ".json":
        with path.open("a") as dest:
            dest.write("\n" + reason + "。\n")
        return
    document = json.loads(path.read_bytes())
    if path.name == "classification-profile.json":
        document["categories"][-1]["description"] += "。" + reason
    elif path.name == "enterprise-policy.json":
        document["ban_rules"].append(reason)
    elif path.name == "enterprise_output_spec.json":
        # A plausible mapping change must still pass recorded production manifests.
        document["files_key"] = "changed_files"
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n")


class AgentStub:
    def run_structured_task(
        self,
        task_kind: TaskKind,
        prompt: str,
        context_files: list[Path],
        output_schema: dict[str, Any],
        timeout_sec: int = 120,
    ) -> dict[str, Any]:
        if task_kind not in get_args(TaskKind) or timeout_sec <= 0:
            raise ValueError("Invalid structured task")
        structured = _workbench_example(task_kind, prompt, output_schema)
        if structured is not None:
            return validate(structured, output_schema)
        text = "\n".join(path.read_text() for path in context_files) or prompt
        result = _example(output_schema, output_schema, text)
        if not isinstance(result, dict):
            raise ValueError("Expected a JSON object schema")
        return validate(result, output_schema)

    def generate_git_diff(
        self,
        repo_worktree: Path,
        prompt: str,
        allowed_paths: list[str],
        timeout_sec: int = 300,
    ) -> AgentDiffResult:
        if timeout_sec <= 0:
            raise ValueError("Timeout must be positive")
        with checkout(repo_worktree, allowed_paths) as tree:
            if allowed_paths:
                file = tree / allowed_paths[0]
                if file.resolve() != file:
                    raise ValueError("Unsafe agent target")
                file.parent.mkdir(parents=True, exist_ok=True)
                _write_proposal(file, prompt)
            return collect_diff(tree, commit_sha(tree, "HEAD"), allowed_paths, allowed_paths[:1])
