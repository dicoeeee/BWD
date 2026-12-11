from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from bwd.kernel.dtos import Sha256
from bwd.kernel.skills import SkillView
from bwd.ports.common import JsonObject, Record

SkillPathCheck = Callable[[SkillView], None]


class S8HarnessRawResult(Record):
    passed: bool
    generic_skill_sha256: Sha256
    catalog_exit_code: int
    drift_detected: bool = False
    blocking_error: str | None = None
    check_summary_json: JsonObject


class SkillEvalHarnessPort(Protocol):
    def run_offline_suite(
        self,
        clean_worktree: Path,
        sealed_evidence_dir: Path,
        isolation_output_dir: Path,
    ) -> S8HarnessRawResult: ...
