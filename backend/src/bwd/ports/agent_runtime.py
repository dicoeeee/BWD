from pathlib import Path
from typing import Any, Literal, Protocol

from bwd.ports.common import Record

TaskKind = Literal["attribution", "pattern_match", "wiki_convert"]


class AgentDiffResult(Record):
    diff_text: str
    modified_files: tuple[str, ...]


class AgentRuntimePort(Protocol):
    def run_structured_task(
        self,
        task_kind: TaskKind,
        prompt: str,
        context_files: list[Path],
        output_schema: dict[str, Any],
        timeout_sec: int = 120,
    ) -> dict[str, Any]: ...
    def generate_git_diff(
        self,
        repo_worktree: Path,
        prompt: str,
        allowed_paths: list[str],
        timeout_sec: int = 300,
    ) -> AgentDiffResult: ...
