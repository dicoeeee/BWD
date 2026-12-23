"""Typed batch submissions, immutable execution inputs and public manifest views."""

from datetime import datetime
from typing import Literal, Self

from pydantic import AliasChoices, Field, model_validator

from bwd.kernel.dtos import Sha256
from bwd.kernel.enums import (
    EntryScenario,
    EvalOptimizationGoal,
    EvalP95EstimationBasis,
    GateStatus,
    SampleGrade,
    SampleTier,
)
from bwd.kernel.skills import DEFAULT_SKILL
from bwd.ports.common import Identifier, JsonObject, Record
from bwd.ports.eval_service import EvalRunStatusResponse, SampleQuery, SampleRef, SampleTagRule

from .report import GateReport


class FrozenPolicy(Record):
    policy_version: Literal["v2"]
    skill_id: Identifier
    supported_entry_scenarios: tuple[EntryScenario, ...] = Field(min_length=1, max_length=4)
    binding_digest: Sha256
    target_refs: tuple[SampleRef, ...]
    required_generic_p0_refs: tuple[SampleRef, ...]
    required_scoped_p0_refs: tuple[SampleRef, ...]
    cross_scenario_refs: tuple[SampleRef, ...]
    migration_refs: tuple[SampleRef, ...]


class PolicyMigration(Record):
    sample_id: Identifier
    baseline_sample_version: int = Field(ge=1)
    candidate_sample_version: int = Field(ge=1)
    confirmed: Literal[True]

    @model_validator(mode="after")
    def check_versions(self) -> Self:
        if self.baseline_sample_version >= self.candidate_sample_version:
            raise ValueError("Policy migration requires an older baseline version")
        return self


class PreviewRequest(SampleQuery):
    skill_id: Identifier = DEFAULT_SKILL
    optimization_goal: EvalOptimizationGoal | None = None
    policy_migrations: tuple[PolicyMigration, ...] = ()


class SkillRef(Record):
    generic_skill_sha256: Sha256
    enterprise_bundle_sha256: Sha256
    skill_download_config: JsonObject = Field(default_factory=dict, validate_default=True)
    model_id: Identifier | None = None


class BatchEvidence(Record):
    skill_id: Identifier = DEFAULT_SKILL
    batch_run_id: Identifier
    dataset_version: Identifier
    is_standard_release: bool = True
    optimization_goal: EvalOptimizationGoal
    baseline_snapshot_id: Identifier | None = None
    candidate_snapshot_id: Identifier | None = None
    s8b_receipt_id: Identifier | None = None
    s8b_passed: bool = False
    s8b_generic_skill_sha256: Sha256 | None = None
    s8b_enterprise_bundle_sha256: Sha256 | None = None
    gate_rule_version: Identifier


class BatchInput(BatchEvidence):
    # A first-freeze precondition, never a column in the stored manifest.
    expected_plan_sha256: Sha256 | None = Field(default=None, exclude_if=lambda v: v is None)
    dataset_manifest_sha256: Sha256
    baseline_skill_ref: SkillRef
    candidate_skill_ref: SkillRef
    rules: tuple[SampleTagRule, ...] = Field(
        default_factory=lambda: (SampleTagRule(),),
        validation_alias=AliasChoices("rules", "tag_query_rules"),
    )
    policy_migrations: tuple[PolicyMigration, ...] = ()


class BatchSubmit(BatchInput):
    @model_validator(mode="after")
    def check_s8b_receipt(self) -> Self:
        receipt = (
            self.s8b_receipt_id,
            self.s8b_generic_skill_sha256,
            self.s8b_enterprise_bundle_sha256,
        )
        if (self.s8b_passed or any(receipt)) and not all(receipt):
            raise ValueError("S8b evidence requires the receipt ID and both Skill digests")
        return self


class FrozenSample(Record):
    sample_id: str
    baseline_sample_version: int
    candidate_sample_version: int
    repeats: int
    is_policy_migrated: bool
    is_must_pass: bool
    sample_tier: SampleTier | None = None
    sample_grade: SampleGrade | None = None
    entry_scenario: EntryScenario | None = None
    inclusion_reasons: tuple[str, ...] = ()
    # Older stored manifests can be inspected even when they lack dispatch metadata.
    product_id: str | None = None
    baseline_product_id: str | None = None


class BatchManifest(BatchEvidence):
    retry_of_batch_id: str | None = None
    selection_policy_json: JsonObject | None = None
    dataset_manifest_sha256: str
    baseline_skill_ref: JsonObject
    candidate_skill_ref: JsonObject
    tag_query_rules: tuple[JsonObject, ...]
    frozen_samples: tuple[FrozenSample, ...]
    paired_runs: int
    total_executions: int
    estimated_container_hours: float
    available_concurrency: int
    estimated_p95_minutes: int
    p95_estimation_basis: EvalP95EstimationBasis
    gate_status: GateStatus | None
    gate_report_json: GateReport | None
    created_at: datetime
    completed_at: datetime | None


class BatchDetail(BatchManifest):
    runs: tuple[EvalRunStatusResponse, ...]
