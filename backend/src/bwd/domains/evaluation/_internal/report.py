"""Wire format for the gate projection. The manifest retains its existing JSONB column."""

from typing import Any, Literal

from bwd.kernel.enums import (
    EntryScenario,
    EvalOptimizationGoal,
    EvalVerdict,
    ExpectedRoute,
    GateStatus,
    PairedReplayCategory,
)
from bwd.ports.common import Record

Axis = Literal["language", "eval_category_code", "difficulty", "sample_tier", "sample_grade"]


class GateReason(Record):
    status: GateStatus
    code: str
    ref: str


class PairRates(Record):
    pairs: int
    baseline: float | None
    candidate: float | None


class TagSlice(PairRates):
    dimension: Axis
    value: str
    baseline_mean_sec: float | None
    candidate_mean_sec: float | None


class TierCoverage(Record):
    required: int
    passed: int


class TierBreakdown(Record):
    generic: TierCoverage
    scoped: TierCoverage
    entry_pass_counts: dict[EntryScenario, int]
    not_applicable: tuple[EntryScenario, ...]


class MigrationVerdict(Record):
    repeat_idx: int | None
    run_uuid: str
    verdict: EvalVerdict | None
    expected_route: ExpectedRoute


class MigrationResult(Record):
    sample_id: str
    baseline_version: int
    candidate_version: int
    candidate_verdicts: tuple[MigrationVerdict, ...] = ()


class GateReport(Record):
    gate_rule_version: str
    optimization_goal: EvalOptimizationGoal
    gate_reasons: tuple[GateReason, ...]
    planned_pairs: int
    effective_pairs: int
    excluded_pair_count: int
    excluded_pairs: dict[str, int]
    infra_by_arm: dict[str, dict[str, int]]
    target_planned_pairs: int
    target_effective_pairs: int
    replay: dict[PairedReplayCategory, PairRates]
    target_by_disposition: dict[str, PairRates]
    slices: dict[str, PairRates]
    uncovered_slices: tuple[EntryScenario, ...]
    policy_migrations: tuple[MigrationResult, ...]
    tolerances: dict[str, float] | None
    tier_breakdown: TierBreakdown | None = None
    cost_means: dict[str, dict[str, float]] | None = None
    target_cost_means: dict[str, dict[str, float]] | None = None
    tag_slices: tuple[TagSlice, ...] = ()

    def __getitem__(self, key: str) -> Any:
        """Keep the existing Python read interface for domain clients."""
        return self.model_dump(include={key})[key]
