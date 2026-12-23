from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from bwd.kernel import enums
from bwd.kernel.models.base import Base, allowed


class ProblemPattern(Base):
    __tablename__ = "problem_patterns"
    __table_args__ = (
        Index("idx_problem_patterns_skill_id", "skill_id"),
        allowed("status", enums.PatternStatus),
        Index("idx_patterns_cat_status", "primary_category", "status"),
    )

    pattern_id: Mapped[str] = mapped_column(primary_key=True)
    primary_category: Mapped[str]
    title: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'emerging'"))
    merged_into_pattern_id: Mapped[str | None] = mapped_column(
        ForeignKey("problem_patterns.pattern_id", ondelete="RESTRICT")
    )
    representative_fingerprint: Mapped[str]
    attribution_type: Mapped[str]
    improvement_layer: Mapped[str]
    occurrences_4w: Mapped[int] = mapped_column(server_default=text("0"))
    priority_score: Mapped[float] = mapped_column(server_default=text("0.0"))
    linked_release_id: Mapped[str | None]
    observation_started_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    skill_id: Mapped[str] = mapped_column(
        ForeignKey("skills.skill_id", ondelete="RESTRICT"), server_default=text("'ci-self-healing'")
    )


class AttributionCard(Base):
    __tablename__ = "attribution_cards"
    __table_args__ = (
        allowed("confidence", enums.ConfidenceLevel),
        Index("idx_attr_cards_fp", "error_fingerprint", "primary_category"),
        Index(
            "idx_attr_cards_audit_week",
            "sampled_for_audit_week",
            postgresql_where=text("sampled_for_audit_week IS NOT NULL"),
        ),
    )

    card_id: Mapped[str] = mapped_column(primary_key=True)
    healing_task_id: Mapped[str] = mapped_column(
        ForeignKey("healing_tasks.healing_task_id", ondelete="CASCADE"), unique=True
    )
    pattern_id: Mapped[str | None] = mapped_column(
        ForeignKey("problem_patterns.pattern_id", ondelete="SET NULL")
    )
    primary_category: Mapped[str]
    reviewed_category: Mapped[str | None]
    classification_issue: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    disposition_verdict: Mapped[str]
    failed_step: Mapped[str | None]
    attribution_type: Mapped[str]
    root_cause: Mapped[str]
    outer_verify_gap: Mapped[str | None]
    correct_approach: Mapped[str | None]
    improvement_target: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))
    error_fingerprint: Mapped[str]
    evidence_refs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'[]'::jsonb")
    )
    confidence: Mapped[str]
    reused_from_card_id: Mapped[str | None] = mapped_column(
        ForeignKey("attribution_cards.card_id", ondelete="SET NULL")
    )
    sampled_for_audit_week: Mapped[str | None]
    human_audit_accurate: Mapped[bool | None]
    human_audit_note: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class PatternEvidenceReview(Base):
    __tablename__ = "pattern_evidence_reviews"
    __table_args__ = (CheckConstraint("revision >= 1"), allowed("verdict", enums.EvidenceVerdict))

    card_id: Mapped[str] = mapped_column(
        ForeignKey("attribution_cards.card_id", ondelete="CASCADE"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(primary_key=True)
    pattern_id: Mapped[str] = mapped_column(
        ForeignKey("problem_patterns.pattern_id", ondelete="RESTRICT")
    )
    source_version: Mapped[str]
    verdict: Mapped[str]
    note: Mapped[str]
    reviewed_by: Mapped[str]
    archive: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class ImprovementProposal(Base):
    __tablename__ = "improvement_proposals"
    __table_args__ = (
        Index("idx_improvement_proposals_skill_id", "skill_id"),
        allowed("risk_level", enums.RiskLevel),
        allowed("status", enums.ProposalStatus),
        Index(
            "idx_proposals_unique_active_week",
            "pattern_id",
            "week_key",
            unique=True,
            postgresql_where=text("pattern_id IS NOT NULL AND status <> 'rejected'"),
        ),
    )

    proposal_id: Mapped[str] = mapped_column(primary_key=True)
    week_key: Mapped[str]
    pattern_id: Mapped[str | None] = mapped_column(
        ForeignKey("problem_patterns.pattern_id", ondelete="SET NULL")
    )
    title: Mapped[str]
    improvement_layer: Mapped[str]
    risk_level: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    git_diff_text: Mapped[str]
    target_files: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    recommended_eval_tags: Mapped[dict[str, Any]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'{}'::jsonb")
    )
    modifies_profile_disposition: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    affected_eval_sample_ids: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    s8a_receipt_id: Mapped[str | None]
    spec_review_items: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True))
    reviewer_note: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    skill_id: Mapped[str] = mapped_column(
        ForeignKey("skills.skill_id", ondelete="RESTRICT"), server_default=text("'ci-self-healing'")
    )


class S8CheckReceipt(Base):
    __tablename__ = "s8_check_receipts"
    __table_args__ = (
        Index("idx_s8_check_receipts_skill_id", "skill_id"),
        allowed("stage", enums.S8Stage),
    )

    receipt_id: Mapped[str] = mapped_column(primary_key=True)
    stage: Mapped[str]
    proposal_or_bundle_id: Mapped[str]
    verified_baseline_json: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))
    cache_reused: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    generic_skill_sha256: Mapped[str]
    enterprise_bundle_sha256: Mapped[str | None]
    catalog_exit_code: Mapped[int]
    drift_detected: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    blocking_error: Mapped[str | None]
    check_summary_json: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    skill_id: Mapped[str] = mapped_column(
        ForeignKey("skills.skill_id", ondelete="RESTRICT"), server_default=text("'ci-self-healing'")
    )
    returned_for_rework_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True)
    )
