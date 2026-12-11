from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from bwd.kernel import enums
from bwd.kernel.models.base import Base, allowed


class EvalSample(Base):
    __tablename__ = "eval_samples"
    __table_args__ = (
        CheckConstraint(
            "sample_grade IN ('p0_must_pass','p1_core','p2_extended') AND (sample_grade = "
            "'p0_must_pass') = is_must_pass",
            name="chk_sample_grade",
        ),
        CheckConstraint(
            "(sample_tier = 'generic' AND product_id = 'shared' AND project_id IS NULL AND "
            "repo_id IS NULL) OR (sample_tier = 'product' AND product_id <> 'shared' AND "
            "product_id <> '' AND project_id IS NULL AND repo_id IS NULL) OR (sample_tier = "
            "'project' AND product_id <> 'shared' AND product_id <> '' AND project_id IS NOT "
            "NULL AND project_id <> '' AND repo_id IS NULL) OR (sample_tier = 'repo' AND "
            "product_id <> 'shared' AND product_id <> '' AND project_id IS NOT NULL AND "
            "project_id <> '' AND repo_id IS NOT NULL AND repo_id <> '')",
            name="chk_sample_tier",
        ),
        allowed("difficulty", enums.EvalDifficulty),
        allowed("expected_disposition", enums.ExpectedDisposition),
        allowed("status", enums.EvalSampleStatus),
        Index(
            "idx_eval_samples_dims",
            "status",
            "language",
            "build_tool",
            "eval_category_code",
            "difficulty",
            "product_id",
        ),
        Index("idx_eval_samples_tags_gin", "custom_tags", postgresql_using="gin"),
        Index(
            "idx_eval_samples_must_pass",
            "is_must_pass",
            postgresql_where=text("is_must_pass = TRUE AND status = 'active'"),
        ),
        {"schema": "legacy_eval"},
    )

    sample_id: Mapped[str] = mapped_column(primary_key=True)
    current_version: Mapped[int] = mapped_column(server_default=text("1"))
    source_task_id: Mapped[str | None]
    lineage_id: Mapped[str]
    split: Mapped[str] = mapped_column(server_default=text("'regression'"))
    product_id: Mapped[str]
    language: Mapped[str]
    build_tool: Mapped[str]
    eval_category_code: Mapped[str]
    difficulty: Mapped[str]
    entry_scenario: Mapped[str]
    skill_runtime_context: Mapped[str]
    expected_disposition: Mapped[str]
    expected_route: Mapped[str]
    is_must_pass: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    custom_tags: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    status: Mapped[str] = mapped_column(server_default=text("'draft_unverified'"))
    repro_verified_at: Mapped[datetime | None]
    avg_duration_min: Mapped[float] = mapped_column(server_default=text("25.0"))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    sample_tier: Mapped[str] = mapped_column(server_default=text("'product'"))
    sample_grade: Mapped[str] = mapped_column(server_default=text("'p1_core'"))
    project_id: Mapped[str | None]
    repo_id: Mapped[str | None]


class EvalSampleVersion(Base):
    __tablename__ = "eval_sample_versions"
    __table_args__ = ({"schema": "legacy_eval"},)

    sample_id: Mapped[str] = mapped_column(
        ForeignKey("legacy_eval.eval_samples.sample_id", ondelete="RESTRICT"), primary_key=True
    )
    sample_version: Mapped[int] = mapped_column(primary_key=True)
    problem_input_uri: Mapped[str]
    scoring_spec_json: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))
    repro_env_meta: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    tags_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))
    content_sha256: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class EvalDatasetRelease(Base):
    __tablename__ = "eval_dataset_releases"
    __table_args__ = ({"schema": "legacy_eval"},)

    dataset_version: Mapped[str] = mapped_column(primary_key=True)
    sample_manifest: Mapped[list[dict[str, Any]]] = mapped_column(JSONB(none_as_null=True))
    manifest_sha256: Mapped[str]
    notes: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class EvalRun(Base):
    __tablename__ = "eval_runs"
    __table_args__ = (
        allowed("arm", enums.EvalArm, nullable=True),
        CheckConstraint("repeat_idx IS NULL OR repeat_idx >= 1"),
        CheckConstraint("attempt_seq >= 1"),
        allowed("execution_status", enums.EvalExecutionStatus),
        allowed("eval_verdict", enums.EvalVerdict, nullable=True),
        allowed("failure_class", enums.EvalFailureClass, nullable=True),
        ForeignKeyConstraint(
            ["sample_id", "sample_version"],
            [
                "legacy_eval.eval_sample_versions.sample_id",
                "legacy_eval.eval_sample_versions.sample_version",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(batch_run_id IS NOT NULL AND arm IS NOT NULL AND repeat_idx IS NOT "
            "NULL) OR (batch_run_id IS NULL AND legacy_eval_id IS NOT NULL)",
            name="chk_eval_run_batch_or_legacy",
        ),
        Index(
            "idx_eval_runs_batch_pair",
            "batch_run_id",
            "sample_id",
            "repeat_idx",
            "arm",
            "is_effective_attempt",
        ),
        Index(
            "idx_eval_runs_attempt_seq",
            "batch_run_id",
            "sample_id",
            "arm",
            "repeat_idx",
            "attempt_seq",
            unique=True,
            postgresql_where=text("batch_run_id IS NOT NULL"),
        ),
        Index(
            "idx_eval_runs_single_effective",
            "batch_run_id",
            "sample_id",
            "arm",
            "repeat_idx",
            unique=True,
            postgresql_where=text("is_effective_attempt = TRUE AND batch_run_id IS NOT NULL"),
        ),
        {"schema": "legacy_eval"},
    )

    run_uuid: Mapped[str] = mapped_column(primary_key=True)
    batch_run_id: Mapped[str | None]
    legacy_eval_id: Mapped[str | None]
    sample_id: Mapped[str]
    sample_version: Mapped[int]
    arm: Mapped[str | None]
    repeat_idx: Mapped[int | None]
    attempt_seq: Mapped[int] = mapped_column(server_default=text("1"))
    idempotency_key: Mapped[str] = mapped_column(unique=True)
    request_payload_sha256: Mapped[str]
    retry_of_uuid: Mapped[str | None] = mapped_column(
        ForeignKey("legacy_eval.eval_runs.run_uuid", ondelete="RESTRICT")
    )
    is_effective_attempt: Mapped[bool] = mapped_column(server_default=text("TRUE"))
    execution_status: Mapped[str]
    eval_verdict: Mapped[str | None]
    failure_class: Mapped[str | None]
    actual_sample_version: Mapped[int | None]
    actual_enterprise_bundle_sha256: Mapped[str | None]
    actual_case_sources: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'[]'::jsonb")
    )
    agent_outcome: Mapped[str | None]
    zero_mod_verified: Mapped[bool | None]
    manifest_parity_verified: Mapped[bool | None]
    host_receipt_version: Mapped[str | None]
    host_receipt_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    duration_sec: Mapped[int | None]
    token_usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    artifacts_uri: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
