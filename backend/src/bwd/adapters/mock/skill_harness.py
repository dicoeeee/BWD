from pathlib import Path
from typing import Literal

from bwd.adapters.skill_harness import run_suite
from bwd.ports.skill_harness import S8HarnessRawResult


class MiniFixtureHarness:
    def __init__(self, runtime_config: dict[str, str] | None = None) -> None:
        self.runtime_config = runtime_config

    mode: Literal["normal", "drift", "catalog_error", "check_fail"] = "normal"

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
            ("--mode", self.mode),
            self.runtime_config,
        )
