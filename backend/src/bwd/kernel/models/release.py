from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from bwd.kernel import enums
from bwd.kernel.models.base import Base, allowed


class Release(Base):
    __tablename__ = "releases"
    __table_args__ = (
        CheckConstraint(
            "(release_kind <> 'standard' OR skill_id IS NOT NULL) AND (release_kind NOT IN "
            "('kb_cold_start','kb_emergency_disable') OR skill_id IS NULL)",
            name="chk_release_skill",
        ),
        Index("idx_releases_skill_id", "skill_id"),
        allowed("release_kind", enums.ReleaseKind),
        allowed("status", enums.ReleaseStatus),
        allowed("pending_operation", enums.ReleasePendingOperation, nullable=True),
        allowed("manual_decision_action", enums.ReleaseManualDecisionAction, nullable=True),
        Index(
            "idx_releases_single_open",
            text("(1)"),
            unique=True,
            postgresql_where=text("status IN ('pending', 'kb_switched', 'PENDING_MANUAL_CONFIRM')"),
        ),
    )

    release_id: Mapped[str] = mapped_column(primary_key=True)
    release_kind: Mapped[str] = mapped_column(server_default=text("'standard'"))
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    pending_operation: Mapped[str | None]
    batch_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("eval_batch_manifests.batch_run_id", ondelete="RESTRICT")
    )
    proposal_ids: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    precondition_receipt_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True)
    )
    is_kb_only: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    expected_old_skill_version: Mapped[str | None]
    expected_old_snapshot_id: Mapped[str | None]
    target_skill_version: Mapped[str | None]
    target_generic_skill_sha256: Mapped[str | None]
    target_enterprise_bundle_sha256: Mapped[str | None]
    target_snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("kb_snapshots.snapshot_id", ondelete="RESTRICT")
    )
    kb_switch_receipt: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    platform_a_receipt: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    manual_confirm_reason: Mapped[str | None]
    manual_decision_by: Mapped[str | None]
    manual_decision_action: Mapped[str | None]
    manual_decision_at: Mapped[datetime | None]
    rolled_back_to_release_id: Mapped[str | None] = mapped_column(
        ForeignKey("releases.release_id", ondelete="RESTRICT")
    )
    created_by: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    activated_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]
    skill_id: Mapped[str | None] = mapped_column(ForeignKey("skills.skill_id", ondelete="RESTRICT"))


class ReleaseAuditEvent(Base):
    __tablename__ = "release_audit_events"

    event_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    release_id: Mapped[str] = mapped_column(ForeignKey("releases.release_id", ondelete="RESTRICT"))
    event_type: Mapped[str]
    detail_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
