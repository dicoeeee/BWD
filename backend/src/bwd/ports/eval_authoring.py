"""Versioned sample content and the authenticated writer grants passed to its owner."""

from typing import Any, Self

from pydantic import Field, model_validator

from bwd.kernel.dtos import Sha256
from bwd.kernel.enums import (
    EntryScenario,
    EvalDifficulty,
    EvalSampleStatus,
    EvalSplit,
    ExpectedDisposition,
    ExpectedRoute,
    SampleGrade,
    SampleTier,
    SkillRuntimeContext,
)
from bwd.kernel.errors import ForbiddenError
from bwd.ports.common import Identifier, JsonObject, Record, ReproEnvMeta


class SampleWriteScope(Record):
    allowed_products: frozenset[str] = frozenset()
    allowed_projects: frozenset[str] = frozenset()
    is_bwd_reviewer: bool = False

    def check(self, product: str, project: str | None, tier: str, protected: bool) -> None:
        if not self.is_bwd_reviewer and (
            tier == "generic"
            or protected
            or product not in self.allowed_products
            or (project is not None and project not in self.allowed_projects)
        ):
            raise ForbiddenError("Sample ownership or P0 protection requires a reviewer")


class SampleDimensions(Record):
    sample_tier: SampleTier = SampleTier.PRODUCT
    sample_grade: SampleGrade = SampleGrade.P1_CORE
    project_id: Identifier | None = None
    repo_id: Identifier | None = None
    product_id: Identifier
    language: Identifier
    build_tool: Identifier
    eval_category_code: Identifier
    difficulty: EvalDifficulty
    entry_scenario: EntryScenario
    skill_runtime_context: SkillRuntimeContext
    expected_disposition: ExpectedDisposition
    expected_route: ExpectedRoute
    is_must_pass: bool = False
    custom_tags: tuple[Identifier, ...] = ()

    @model_validator(mode="before")
    @classmethod
    def map_legacy_dimensions(cls, value: Any) -> Any:
        if isinstance(value, dict):
            value = dict(value)
            value.setdefault(
                "sample_tier", "generic" if value.get("product_id") == "shared" else "product"
            )
            if "sample_grade" not in value:
                value["sample_grade"] = "p0_must_pass" if value.get("is_must_pass") else "p1_core"
            value.setdefault("is_must_pass", value["sample_grade"] == "p0_must_pass")
        return value

    @model_validator(mode="after")
    def validate_dimensions(self) -> Self:
        if (self.sample_grade == "p0_must_pass") != self.is_must_pass:
            raise ValueError("P0 grade must match is_must_pass")
        tier = self.sample_tier
        if (
            (tier == "generic") != (self.product_id == "shared")
            or (tier in ("project", "repo")) != (self.project_id is not None)
            or (tier == "repo") != (self.repo_id is not None)
        ):
            raise ValueError("Sample owner must match its tier")
        return self


class EvalSampleUpsertRequest(SampleDimensions):
    sample_id: Identifier
    lineage_id: Identifier
    source_task_id: Identifier | None = None
    split: EvalSplit = EvalSplit.REGRESSION
    avg_duration_min: float = Field(default=25, gt=0)
    problem_input_uri: Identifier
    scoring_spec_json: JsonObject
    repro_env_meta: ReproEnvMeta | None = None
    status: EvalSampleStatus = EvalSampleStatus.DRAFT_UNVERIFIED


class EvalSampleVersionRecord(EvalSampleUpsertRequest):
    sample_version: int
    content_sha256: Sha256


class EvalSampleVersionDetail(EvalSampleVersionRecord):
    """Governance read of one version, including the outcome of its own repro check."""

    repro_verified: bool


class EvalSamplePatchRequest(Record):
    """Only explicitly supplied fields change, under the sample writer's lock."""

    expected_sample_version: int | None = Field(default=None, ge=1, strict=True)
    expected_status: EvalSampleStatus | None = None
    append_tags: tuple[Identifier, ...] | None = Field(default=None, min_length=1)
    sample_tier: SampleTier | None = None
    sample_grade: SampleGrade | None = None
    project_id: Identifier | None = None
    repo_id: Identifier | None = None
    lineage_id: Identifier | None = None
    source_task_id: Identifier | None = None
    product_id: Identifier | None = None
    language: Identifier | None = None
    build_tool: Identifier | None = None
    eval_category_code: Identifier | None = None
    difficulty: EvalDifficulty | None = None
    entry_scenario: EntryScenario | None = None
    skill_runtime_context: SkillRuntimeContext | None = None
    expected_disposition: ExpectedDisposition | None = None
    expected_route: ExpectedRoute | None = None
    is_must_pass: bool | None = None
    custom_tags: tuple[Identifier, ...] | None = None
    split: EvalSplit | None = None
    avg_duration_min: float | None = Field(default=None, gt=0)
    problem_input_uri: Identifier | None = None
    scoring_spec_json: JsonObject | None = None
    repro_env_meta: ReproEnvMeta | None = None
    status: EvalSampleStatus | None = None

    @model_validator(mode="after")
    def validate_supplied_fields(self) -> Self:
        if self.append_tags is not None and self.custom_tags is not None:
            raise ValueError("Choose append_tags or custom_tags, not both")
        for name in self.model_fields_set - {
            "repro_env_meta",
            "source_task_id",
            "project_id",
            "repo_id",
        }:
            if getattr(self, name) is None:
                raise ValueError(f"Sample field {name} must have a value")
        return self
