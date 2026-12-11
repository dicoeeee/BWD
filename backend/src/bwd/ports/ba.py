from datetime import datetime
from typing import Protocol

from pydantic import AwareDatetime, Field

from bwd.kernel.enums import (
    AgentReportOutcome,
    CaseSourceType,
    DiffExtractStatus,
    EntryScenario,
    OuterFinalStatus,
    SchedulerExitReason,
    SkillRuntimeContext,
)
from bwd.ports.common import Identifier, JsonObject, Record, ReproEnvMeta, StringMap, TokenUsage


class RepoBaseline(Record):
    repo_id: str
    repo_url: str
    baseline_sha: str


class BaTask(Record):
    healing_task_id: Identifier
    ba_updated_at: AwareDatetime
    product_id: str
    project_id: str
    entry_scenario: EntryScenario
    log_source: str
    skill_runtime_context: SkillRuntimeContext
    repo_id: str | None = None
    mr_iid: str | None = None
    mr_ref: str | None = None
    repo_baselines: tuple[RepoBaseline, ...] = ()
    skill_version: str
    release_id: str | None = None
    case_source_type: CaseSourceType
    bwd_snapshot_id: str | None = None
    outer_final_status: OuterFinalStatus
    diff_extract_status: DiffExtractStatus
    candidate_diff_uri: str | None = None
    repro_env_meta: ReproEnvMeta | None = None
    ba_source_id: str | None = None
    task_started_at: datetime
    task_finished_at: datetime | None = None


class BaRound(Record):
    round_no: int = Field(ge=1)
    invocation_id: Identifier
    scheduler_exit_reason: SchedulerExitReason
    agent_report_outcome: AgentReportOutcome | None = None
    report_missing: bool
    outer_verify_run_id: str | None = None
    outer_verify_status: OuterFinalStatus | None = None
    candidate_fingerprint: str | None = None
    artifact_refs: StringMap
    prev_round_memory_summary: str | None = None
    case_access_records: tuple[JsonObject, ...] = ()
    duration_sec: int | None = None
    token_usage: TokenUsage | None = None


class BaTaskBundle(Record):
    skill_id: Identifier | None = None
    task: BaTask
    rounds: tuple[BaRound, ...]
    click_apply_event: bool = False
    click_apply_at: datetime | None = None


class BaTaskPage(Record):
    items: tuple[BaTask, ...]
    next_cursor: str | None
    has_more: bool


class BaPlatformPort(Protocol):
    def list_updated_tasks(self, cursor: str | None = None, limit: int = 200) -> BaTaskPage: ...
    def get_task_bundle(self, healing_task_id: str) -> BaTaskBundle: ...
    def fetch_artifact_bytes(self, artifact_ref: str) -> bytes: ...
