from pathlib import Path

from bwd.adapters.skill_harness import run_suite
from bwd.ports.skill_harness import S8HarnessRawResult


class RealRepoHarness:
    def __init__(self, runtime_config: dict[str, str] | None = None) -> None:
        self.runtime_config = runtime_config

    def run_offline_suite(
        self,
        clean_worktree: Path,
        sealed_evidence_dir: Path,
        isolation_output_dir: Path,
    ) -> S8HarnessRawResult:
        return run_suite(
            clean_worktree,
            sealed_evidence_dir,
            isolation_output_dir,
            runtime_config=self.runtime_config,
        )
