from datetime import datetime
from typing import Any

from sqlalchemy import (
    ForeignKey,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from bwd.kernel import enums
from bwd.kernel.models.base import Base, allowed


class EvalBatchManifest(Base):
    __tablename__ = "eval_batch_manifests"
    __table_args__ = (
        Index("idx_eval_batch_manifests_skill_id", "skill_id"),
        allowed("optimization_goal", enums.EvalOptimizationGoal),
        allowed("p95_estimation_basis", enums.EvalP95EstimationBasis),
        allowed("gate_status", enums.GateStatus, nullable=True),
    )

    batch_run_id: Mapped[str] = mapped_column(primary_key=True)
    dataset_version: Mapped[str]
    dataset_manifest_sha256: Mapped[str]
    is_standard_release: Mapped[bool] = mapped_column(server_default=text("TRUE"))
    optimization_goal: Mapped[str]
    baseline_skill_ref: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))
    candidate_skill_ref: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))
    s8b_receipt_id: Mapped[str | None]
    s8b_passed: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    s8b_generic_skill_sha256: Mapped[str | None]
    s8b_enterprise_bundle_sha256: Mapped[str | None]
    baseline_snapshot_id: Mapped[str | None]
    candidate_snapshot_id: Mapped[str | None]
    gate_rule_version: Mapped[str]
    tag_query_rules: Mapped[list[dict[str, Any]]] = mapped_column(JSONB(none_as_null=True))
    frozen_samples: Mapped[list[dict[str, Any]]] = mapped_column(JSONB(none_as_null=True))
    paired_runs: Mapped[int]
    total_executions: Mapped[int]
    estimated_container_hours: Mapped[float]
    available_concurrency: Mapped[int]
    estimated_p95_minutes: Mapped[int]
    p95_estimation_basis: Mapped[str] = mapped_column(server_default=text("'heuristic_from_avg'"))
    gate_status: Mapped[str | None]
    gate_report_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    completed_at: Mapped[datetime | None]
    skill_id: Mapped[str] = mapped_column(
        ForeignKey("skills.skill_id", ondelete="RESTRICT"), server_default=text("'ci-self-healing'")
    )
    selection_policy_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    retry_of_batch_id: Mapped[str | None] = mapped_column(
        ForeignKey("eval_batch_manifests.batch_run_id"), unique=True
    )
    archived_runs_json: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB(none_as_null=True)
    )


class EvalFakeFixFinding(Base):
    __tablename__ = "eval_fake_fix_findings"
    __table_args__ = (
        allowed("source_type", enums.FindingSourceType),
        allowed("rule_code", enums.FakeFixRuleCode),
        allowed("state", enums.FakeFixState),
        UniqueConstraint(
            "source_type", "source_ref_id", "rule_code", "rule_version", "evidence_digest"
        ),
        Index("idx_fake_fix_batch_state", "batch_run_id", "state"),
    )

    finding_id: Mapped[str] = mapped_column(primary_key=True)
    source_type: Mapped[str]
    source_ref_id: Mapped[str]
    batch_run_id: Mapped[str | None]
    sample_id: Mapped[str | None]
    repeat_idx: Mapped[int | None]
    rule_version: Mapped[str]
    rule_code: Mapped[str]
    state: Mapped[str] = mapped_column(server_default=text("'rule_triggered'"))
    evidence_digest: Mapped[str]
    candidate_diff_sha256: Mapped[str | None]
    evidence_excerpt: Mapped[str]
    waiver_reason: Mapped[str | None]
    reviewed_by: Mapped[str | None]
    reviewed_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
