"""Typed projections of the archived facts, including nullable pre-BWD fields."""

from collections.abc import Iterable
from datetime import UTC, date, datetime, time
from typing import Any, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from bwd.kernel.enums import (
    AgentReportOutcome,
    CaseSourceType,
    ClassificationDisposition,
    DiffExtractStatus,
    EntryScenario,
    MrLifecycleState,
    OuterFinalStatus,
    PostAdoptionLabel,
    SchedulerExitReason,
    SkillResolutionSource,
    SkillRuntimeContext,
)
from bwd.kernel.models import RoundClassification
from bwd.ports.ba import RepoBaseline
from bwd.ports.common import ReproEnvMeta, TokenUsage


class ScopeFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: str | None = None
    project_id: str | None = None


class TaskFilter(ScopeFilter):
    skill_id: str | None = None
    entry_scenario: EntryScenario | None = None
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0, le=2**63 - 1)
    release_id: str | None = None
    case_source_type: CaseSourceType | None = None
    outer_final_status: OuterFinalStatus | None = None
    signal_tag: str | None = None
    primary_category: str | None = None
    date_from: AwareDatetime | date | None = None
    date_to: AwareDatetime | date | None = None

    @property
    def start(self) -> datetime | None:
        if self.date_from is None or isinstance(self.date_from, datetime):
            return self.date_from
        return datetime.combine(self.date_from, time.min, tzinfo=UTC)

    @property
    def end(self) -> datetime | None:
        if self.date_to is None or isinstance(self.date_to, datetime):
            return self.date_to
        return datetime.combine(self.date_to, time.max, tzinfo=UTC)

    @model_validator(mode="after")
    def ordered_dates(self) -> Self:
        if self.start and self.end and self.start > self.end:
            raise ValueError("date_from must be on or before date_to")
        return self


class DetailFilter(ScopeFilter):
    round_no: int | None = Field(default=None, ge=1)
    artifact: str | None = Field(
        default=None,
        description="Preview a named round artifact, or task candidate_diff / human_net_diff.",
    )


class Projection(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TaskView(Projection):
    skill_id: str
    skill_resolution_source: SkillResolutionSource
    binding_snapshot_ref: str | None
    healing_task_id: str
    product_id: str
    project_id: str
    lineage_id: str
    entry_scenario: EntryScenario
    log_source: str
    skill_runtime_context: SkillRuntimeContext
    repo_id: str | None
    mr_iid: str | None
    mr_ref: str | None
    repo_baselines: list[RepoBaseline]
    skill_version: str
    release_id: str | None
    case_source_type: CaseSourceType
    bwd_snapshot_id: str | None
    outer_final_status: OuterFinalStatus
    diff_extract_status: DiffExtractStatus
    candidate_diff_uri: str | None
    repro_env_meta: ReproEnvMeta | None
    ba_source_id: str | None
    ba_updated_at: datetime | None
    signal_tags: list[str]
    post_adoption_label: PostAdoptionLabel
    task_started_at: datetime
    task_finished_at: datetime | None
    created_at: datetime
    updated_at: datetime


class RoundView(Projection):
    healing_task_id: str
    round_no: int
    invocation_id: str
    scheduler_exit_reason: SchedulerExitReason
    agent_report_outcome: AgentReportOutcome | None
    report_missing: bool
    outer_verify_run_id: str | None
    outer_verify_status: OuterFinalStatus | None
    candidate_fingerprint: str | None
    artifacts_uris: dict[str, str]
    parsed_report_sections: dict[str, str] | None
    prev_round_memory_summary: str | None
    case_access_records: list[dict[str, Any]]
    duration_sec: int | None
    token_usage: TokenUsage | None
    created_at: datetime
    updated_at: datetime


class Attempt(Projection):
    attempt_idx: int = Field(ge=1)
    candidate_fingerprint: str | None = None
    local_verify_result: str | None = None
    decision_control: str | None = None
    evidence_ref: str | None = None


class AttemptView(Attempt):
    invocation_id: str
    created_at: datetime


class Classification(Projection):
    failure_object_idx: int
    profile_id: str
    profile_version: str
    initial_path: str | None
    final_path: str
    primary_category: str
    all_categories: list[str]
    selected_disposition: ClassificationDisposition
    policy_banned: bool


class ClassificationView(Classification):
    id: int
    healing_task_id: str
    round_no: int
    created_at: datetime


class MrBackfillView(Projection):
    healing_task_id: str
    repo_id: str
    mr_iid: str
    mr_ref: str
    mr_state: MrLifecycleState
    click_apply_event: bool
    click_apply_at: datetime | None
    candidate_fingerprint: str | None
    failed_commit_sha: str | None
    green_commit_sha: str | None
    merged_commit_sha: str | None
    merged_at: datetime | None
    reverted_event: bool
    reverted_at: datetime | None
    repo_diff_ranges: list[dict[str, Any]]
    human_net_diff_uri: str | None
    human_modified_files: list[dict[str, Any]]
    candidate_modified_files: list[dict[str, Any]]
    diff_similarity_score: float | None
    last_synced_at: datetime


def classification_categories(
    rows: Iterable[RoundClassification | ClassificationView],
) -> list[str]:
    ordered = sorted(rows, key=lambda r: (-r.round_no, r.failure_object_idx))
    return list(
        dict.fromkeys(
            name.strip()
            for r in ordered
            for name in (r.primary_category, *r.all_categories)
            if name.strip()
        )
    )


class AttributionView(Projection):
    all_categories: list[str] = Field(default_factory=list)
    card_id: str
    healing_task_id: str
    pattern_id: str | None
    primary_category: str
    reviewed_category: str | None
    classification_issue: bool
    disposition_verdict: str
    failed_step: str | None
    attribution_type: str
    root_cause: str
    outer_verify_gap: str | None
    correct_approach: str | None
    improvement_target: dict[str, Any] | None
    error_fingerprint: str
    evidence_refs: list[dict[str, Any]]
    confidence: str
    reused_from_card_id: str | None
    sampled_for_audit_week: str | None
    human_audit_accurate: bool | None
    human_audit_note: str | None
    created_at: datetime


class TaskPage(BaseModel):
    items: list[TaskView]
    total: int
    limit: int
    offset: int


class ArchivedReport(BaseModel):
    sections: dict[str, str]
    primary_categories: list[str]
    all_categories: list[str]


class ArtifactPreview(BaseModel):
    uri: str
    text: str
    truncated: bool
    report: ArchivedReport | None = None


class TaskDetail(BaseModel):
    task: TaskView
    rounds: list[RoundView]
    attempts: list[AttemptView]
    classifications: list[ClassificationView]
    mr_backfill: MrBackfillView | None
    attribution_card: AttributionView | None
    artifact_preview: ArtifactPreview | None
