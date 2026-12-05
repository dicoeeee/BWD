from pathlib import Path
from typing import Any

from bwd.ports.agent_runtime import AgentDiffResult, TaskKind


class EnterpriseAgentAdapter:
    def run_structured_task(
        self,
        task_kind: TaskKind,
        prompt: str,
        context_files: list[Path],
        output_schema: dict[str, Any],
        timeout_sec: int = 120,
    ) -> dict[str, Any]:
        raise NotImplementedError("EnterpriseAgentAdapter is not configured")

    def generate_git_diff(
        self,
        repo_worktree: Path,
        prompt: str,
        allowed_paths: list[str],
        timeout_sec: int = 300,
    ) -> AgentDiffResult:
        raise NotImplementedError("EnterpriseAgentAdapter is not configured")
