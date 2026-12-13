from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from bwd.adapters.skill_harness import run_suite
from bwd.ports.skill_harness import DEFAULT_EVAL_DIR, DEFAULT_SKILL_DIR, S8HarnessRawResult


class MiniFixtureHarness:
    def __init__(self, runtime_config: dict[str, str] | None = None) -> None:
        self.runtime_config = runtime_config

    mode: Literal["normal", "drift", "catalog_error", "check_fail"] = "normal"

    def run_offline_suite(
        self,
        clean_worktree: Path,
        sealed_evidence_dir: Path,
        isolation_output_dir: Path,
        *,
        skill_dir: str = DEFAULT_SKILL_DIR,
        eval_dir: str = DEFAULT_EVAL_DIR,
        runtime_config: Mapping[str, str] | None = None,
    ) -> S8HarnessRawResult:
        return run_suite(
            clean_worktree,
            sealed_evidence_dir,
            isolation_output_dir,
            ("--mode", self.mode),
            runtime_config=self.runtime_config if runtime_config is None else runtime_config,
            skill_dir=skill_dir,
            eval_dir=eval_dir,
        )
