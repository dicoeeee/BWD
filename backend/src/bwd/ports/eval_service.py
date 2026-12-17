import math
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Protocol, Self

from pydantic import AliasChoices, ConfigDict, Field, field_validator, model_validator

from bwd.kernel.dtos import HostVerificationReceipt, Sha256
from bwd.kernel.enums import (
    EntryScenario,
    EvalArm,
    EvalExecutionStatus,
    EvalFailureClass,
    EvalP95EstimationBasis,
    EvalSampleStatus,
    EvalVerdict,
    FakeFixRuleCode,
    FakeFixState,
    SampleTier,
)
from bwd.kernel.errors import ConflictError
from bwd.ports.common import Identifier, JsonObject, Record, TokenUsage
from bwd.ports.eval_authoring import (
    EvalSamplePatchRequest as EvalSamplePatchRequest,
)
from bwd.ports.eval_authoring import (
    EvalSampleUpsertRequest as EvalSampleUpsertRequest,
)
from bwd.ports.eval_authoring import (
    EvalSampleVersionDetail as EvalSampleVersionDetail,
)
from bwd.ports.eval_authoring import (
    EvalSampleVersionRecord as EvalSampleVersionRecord,
)
from bwd.ports.eval_authoring import (
    SampleDimensions as SampleDimensions,
)
from bwd.ports.eval_authoring import (
    SampleWriteScope as SampleWriteScope,
)


class SampleRef(Record):
    sample_id: Identifier
    sample_version: int = Field(ge=1)


class SampleRouting(SampleRef):
    """Immutable version coordinates used for Skill eligibility."""

    entry_scenario: EntryScenario
    sample_tier: SampleTier
    product_id: Identifier
    project_id: Identifier | None
    repo_id: Identifier | None
    language: Identifier
    build_tool: Identifier
    is_must_pass: bool


class SampleReproResult(SampleRef):
    verified: bool
    status: EvalSampleStatus
    repro_verified_at: datetime | None


class DatasetFreezeRequest(Record):
    dataset_version: Identifier
    sample_ids: tuple[Identifier, ...] | None = None
    notes: str | None = None


class DatasetReleaseRecord(Record):
    dataset_version: str
    sample_manifest: tuple[SampleRef, ...]
    manifest_sha256: Sha256
    notes: str | None
    created_at: datetime


class EvalHeatmapResponse(Record):
    total_samples: int
    dimension_distribution: JsonObject
    cells: tuple[JsonObject, ...]


class SampleTagRule(Record):
    # These same filter objects are accepted in a query and returned on a proposal.
    model_config = ConfigDict(json_schema_mode_override="validation")

    filters: JsonObject = Field(default_factory=dict, validate_default=True)
    repeats: int = Field(default=1, ge=1)

    @field_validator("filters")
    @classmethod
    def check_filters(cls, filters: JsonObject) -> JsonObject:
        for field, values in filters.items():
            if field not in SampleDimensions.model_fields and field not in (
                "sample_id",
                "lineage_id",
            ):
                raise ValueError(f"Unknown sample dimension: {field}")
            if isinstance(values, Mapping):
                if set(values) != {"in"} or not isinstance(values["in"], tuple):
                    raise ValueError(f"Expected an IN list for {field}")
                values = values["in"]
            options = values if isinstance(values, tuple) else (values,)
            kind = bool if field == "is_must_pass" else str
            if not options or not all(isinstance(value, kind) for value in options):
                raise ValueError(f"Invalid tag filter: {field}")
        return filters

    def matches(self, row: EvalSampleVersionRecord) -> bool:
        for name, value in self.filters.items():
            explicit_in = isinstance(value, Mapping)
            if explicit_in:
                options = value["in"]
            else:
                options = value if isinstance(value, tuple) else (value,)
            if name == "custom_tags":
                if explicit_in and set(options).isdisjoint(row.custom_tags):
                    return False
                if not explicit_in and not set(options).issubset(row.custom_tags):
                    return False
            elif getattr(row, name) not in options:
                return False
        return True


class SampleQuery(Record):
    is_standard_release: bool = False
    dataset_version: Identifier | None = None
    status: EvalSampleStatus | None = EvalSampleStatus.ACTIVE
    rules: tuple[SampleTagRule, ...] = Field(default_factory=lambda: (SampleTagRule(),))


class SampleTagQueryRequest(SampleQuery):
    eligible_refs: tuple[SampleRef, ...] | None = None

    def resolve_release_rules(self, cross_scenario_tag: str | None) -> Self:
        if not self.is_standard_release:
            return self
        if self.status not in (None, EvalSampleStatus.ACTIVE):
            raise ConflictError("A standard release requires active samples")
        rules = (
            *self.rules,
            SampleTagRule(filters={"is_must_pass": True}),
            *(
                (SampleTagRule(filters={"custom_tags": cross_scenario_tag}),)
                if cross_scenario_tag
                else ()
            ),
        )
        return self.model_copy(
            update={
                "rules": rules,
                "status": EvalSampleStatus.ACTIVE,
                "is_standard_release": False,
            }
        )


class SelectedSample(EvalSampleVersionRecord):
    repeats: int


class SampleTagQueryResponse(Record):
    deduped_samples: tuple[SelectedSample, ...]
    dimension_distribution: JsonObject
    paired_runs: int
    total_executions: int
    estimated_container_hours: float
    available_concurrency: int
    estimated_p95_minutes: int
    p95_estimation_basis: EvalP95EstimationBasis

    @classmethod
    def from_arm_durations(
        cls,
        samples: Sequence[SelectedSample],
        distribution: JsonObject,
        concurrency: int,
        baselines: Mapping[str, EvalSampleVersionRecord] | None = None,
    ) -> Self:
        """Estimate queue load from the two version-specific durations in each pair."""
        baseline_versions = baselines or {}
        paired = sum(s.repeats for s in samples)
        minutes = 0.0
        longest_arm = 0.0
        for candidate in samples:
            baseline = baseline_versions.get(candidate.sample_id, candidate)
            minutes += candidate.repeats * (baseline.avg_duration_min + candidate.avg_duration_min)
            longest_arm = max(longest_arm, baseline.avg_duration_min, candidate.avg_duration_min)
        return cls(
            deduped_samples=tuple(samples),
            dimension_distribution=distribution,
            paired_runs=paired,
            total_executions=2 * paired,
            estimated_container_hours=minutes / 60,
            available_concurrency=concurrency,
            estimated_p95_minutes=math.ceil(1.2 * max(longest_arm, minutes / concurrency)),
            p95_estimation_basis=EvalP95EstimationBasis.HEURISTIC_FROM_AVG,
        )


class EvalTriggerRequest(Record):
    legacy_eval_id: Identifier | None = Field(
        default=None, validation_alias=AliasChoices("legacy_eval_id", "eval_id")
    )
    batch_run_id: Identifier | None = None
    sample_id: Identifier | None = None
    sample_version: int | None = Field(default=None, ge=1)
    arm: EvalArm | None = None
    repeat_idx: int | None = Field(default=None, ge=1)
    attempt_seq: int = Field(default=1, ge=1)
    idempotency_key: Identifier | None = None
    retry_of_uuid: Identifier | None = None
    skill_download_config: JsonObject = Field(default_factory=dict, validate_default=True)
    expected_enterprise_bundle_sha256: Sha256 | None = None
    bwd_snapshot_id: Identifier | None = None
    product_id: Identifier | None = None
    model_id: Identifier | None = None

    @model_validator(mode="after")
    def require_run_identity(self) -> Self:
        if self.legacy_eval_id:
            if self.sample_id not in (None, self.legacy_eval_id):
                raise ValueError("Legacy eval ID must match the sample")
            if any((self.batch_run_id, self.arm, self.repeat_idx, self.retry_of_uuid)):
                raise ValueError("Mixed batch and legacy trigger")
        elif not all(
            (
                self.batch_run_id,
                self.sample_id,
                self.sample_version,
                self.arm,
                self.repeat_idx,
                self.idempotency_key,
                self.expected_enterprise_bundle_sha256,
                self.product_id,
            )
        ):
            raise ValueError("Incomplete batch trigger")
        if (self.attempt_seq > 1) != (self.retry_of_uuid is not None):
            raise ValueError("A retry must identify its previous attempt")
        return self


class EvalTriggerResponse(Record):
    run_uuid: str
    idempotency_key: str


class RunFinding(Record):
    state: FakeFixState
    rule_code: FakeFixRuleCode
    evidence_digest: Sha256


class EvalRunStatusResponse(Record):
    run_uuid: str
    batch_run_id: str | None
    sample_id: str
    sample_version: int
    arm: EvalArm | None
    repeat_idx: int | None
    attempt_seq: int
    retry_of_uuid: str | None
    is_effective_attempt: bool
    execution_status: EvalExecutionStatus
    eval_verdict: EvalVerdict | None
    failure_class: EvalFailureClass | None
    actual_sample_version: int | None
    actual_enterprise_bundle_sha256: Sha256 | None
    duration_sec: int | None
    token_usage: TokenUsage | None
    actual_case_sources: tuple[JsonObject, ...]
    host_receipt_version: str | None
    host_receipt: HostVerificationReceipt | None
    zero_mod_verified: bool | None
    manifest_parity_verified: bool | None
    fake_fix_findings: tuple[RunFinding, ...] = ()


class EvalServicePort(Protocol):
    def list_sample_routing(self, refs: tuple[SampleRef, ...] | None = None) -> list[SampleRouting]:
        """Project routing coordinates for active heads, or for exactly the supplied versions."""
        ...

    def query_samples(self, request: SampleTagQueryRequest) -> SampleTagQueryResponse: ...
    def list_dataset_releases(self) -> list[DatasetReleaseRecord]: ...

    def get_dataset_release(self, dataset_version: str) -> DatasetReleaseRecord: ...
    def upsert_sample(
        self,
        request: EvalSampleUpsertRequest,
        *,
        actor: SampleWriteScope | None = None,
        create_only: bool = False,
    ) -> EvalSampleVersionRecord: ...
    def patch_sample(
        self,
        sample_id: str,
        request: EvalSamplePatchRequest,
        *,
        actor: SampleWriteScope | None = None,
    ) -> EvalSampleVersionRecord: ...
    def get_sample_version(
        self, sample_id: str, sample_version: int
    ) -> EvalSampleVersionDetail: ...
    def verify_sample_repro(self, sample_id: str, sample_version: int) -> SampleReproResult: ...
    def get_sample_heatmap(self) -> EvalHeatmapResponse: ...
    def freeze_dataset_release(self, request: DatasetFreezeRequest) -> DatasetReleaseRecord: ...
    def trigger_run(self, request: EvalTriggerRequest) -> EvalTriggerResponse: ...
    def get_run_status(self, run_uuid: str) -> EvalRunStatusResponse: ...
    def list_batch_runs(self, batch_run_id: str) -> list[EvalRunStatusResponse]: ...
    def cancel_run(self, run_uuid: str) -> EvalRunStatusResponse: ...
