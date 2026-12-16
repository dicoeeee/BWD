"""HTTP projections and the agent's structured output contracts."""

from collections import Counter
from datetime import UTC, date, datetime, time
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, model_validator

from bwd.domains.collector.facade import AttributionView
from bwd.kernel.enums import (
    AttributionType,
    CaseSourceType,
    ConfidenceLevel,
    DiffExtractStatus,
    DispositionVerdict,
    EntryScenario,
    ImprovementLayer,
    PatternStatus,
    PostAdoptionLabel,
    SkillRuntimeContext,
)
from bwd.kernel.skills import DEFAULT_SKILL
from bwd.ports.common import Record


def monday(key: str) -> datetime:
    year, week = key.split("-W")
    day = date.fromisocalendar(int(year), int(week), 1)
    return datetime.combine(day, time.min, tzinfo=UTC)


def week_of(stamp: datetime) -> str:
    iso = stamp.astimezone(UTC).isocalendar()
    return f"{iso.year:04}-W{iso.week:02}"


def _valid_week(key: str) -> str:
    if week_of(monday(key)) != key:
        raise ValueError("Expected a UTC ISO week in YYYY-Www form")
    return key


WeekKey = Annotated[str, Field(pattern=r"^[0-9]{4}-W[0-9]{2}$"), AfterValidator(_valid_week)]


class Improvement(Record):
    layer: ImprovementLayer
    location: str
    description: str


class Conclusion(Record):
    reviewed_category: str | None = None
    classification_issue: bool = False
    disposition_verdict: DispositionVerdict
    attribution_type: AttributionType
    root_cause: str = Field(min_length=1)
    failed_step: str | None = None
    outer_verify_gap: str | None = None
    correct_approach: str | None = None
    improvement_target: Improvement
    confidence: ConfidenceLevel


class Match(Record):
    same_fix: StrictBool


class WorkbenchWrite(Record):
    skill_id: str = DEFAULT_SKILL


class Grade(WorkbenchWrite):
    human_audit_accurate: StrictBool
    human_audit_note: str | None = None
    expected_analysis_digest: str | None = Field(
        default=None, description="Compare with the stored attribution digest when supplied."
    )


class Patch(WorkbenchWrite):
    status: PatternStatus | None = None
    title: str | None = Field(default=None, min_length=1, pattern=r"\S")

    @model_validator(mode="after")
    def require_change(self) -> Self:
        if self.status is None and self.title is None:
            raise ValueError("Supply a title or a status")
        return self


class Merge(WorkbenchWrite):
    source_pattern_id: str
    target_pattern_id: str


class Ratio(BaseModel):
    numerator: int
    denominator: int
    rate: float | None

    @classmethod
    def counts(cls, n: int, d: int) -> Self:
        return cls(numerator=n, denominator=d, rate=n / d if d else None)


class Accuracy(Ratio):
    label: Literal["已抽检样本准确率"] = "已抽检样本准确率"


class AuditCard(AttributionView):
    analysis_digest: str | None = Field(
        description="Stored attribution digest for this task, if available."
    )
    entry_scenario: EntryScenario
    skill_runtime_context: SkillRuntimeContext
    case_source_type: CaseSourceType
    bwd_snapshot_id: str | None
    diff_extract_status: DiffExtractStatus
    post_adoption_label: PostAdoptionLabel
    product_id: str
    project_id: str
    skill_version: str
    release_id: str | None
    outer_final_status: str
    signal_tags: list[str]
    rounds: int


class AuditSample(BaseModel):
    weekly_audit_cap: int
    weekly_audit_cap_mode: Literal["per_skill", "global"]
    available_weeks: list[str]
    week_key: str | None
    items: list[AuditCard]
    accuracy: Accuracy


class PatternWeek(BaseModel):
    week_key: WeekKey
    count: int
    total: int
    rate: float | None

    @classmethod
    def series(
        cls, weeks: list[str], counts: Counter[str], totals: Counter[str]
    ) -> list[Self]:
        return [
            cls(
                week_key=w, count=counts[w], total=totals[w],
                rate=counts[w] / totals[w] if totals[w] else None,
            )
            for w in weeks
        ]


class PatternView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    skill_id: str
    pattern_id: str
    title: str
    primary_category: str
    representative_fingerprint: str
    attribution_type: AttributionType
    improvement_layer: ImprovementLayer
    status: PatternStatus
    merged_into_pattern_id: str | None
    priority_score: float
    occurrences_4w: int
    weekly_trend: list[PatternWeek] = Field(default_factory=list)
    linked_release_id: str | None
    observation_started_at: datetime | None


class WeeklyKpis(BaseModel):
    single_round_clean_pass: Ratio
    round1_outer_fail: Ratio
    round1_local_pass_outer_fail: Ratio
    multi_round_outer_success: Ratio
    outer_success: Ratio
    excluded: Ratio


class SignalCount(BaseModel):
    primary_category: str
    signal_tag: str
    count: int


class ReleaseSummary(BaseModel):
    release_id: str | None
    task_count: int
    kpis: WeeklyKpis


class Overview(BaseModel):
    week_key: str | None
    available_weeks: list[str]
    task_count: int
    kpis: WeeklyKpis
    excluded_counts: dict[str, int]
    signal_distribution: list[SignalCount]
    top_patterns: list[PatternView]
    release_comparison: list[ReleaseSummary]
    attribution_accuracy: Accuracy
