"""Deterministic offline responses with the same validation as the local bridge."""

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
                with file.open("a") as dest:
                    dest.write(prompt + "\n")
            return collect_diff(tree, commit_sha(tree, "HEAD"), allowed_paths, allowed_paths[:1])
