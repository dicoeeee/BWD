from datetime import datetime
from typing import Any

from sqlalchemy import ARRAY, CheckConstraint, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from bwd.kernel import enums
from bwd.kernel.models.base import Base, allowed


class WorkbenchDiscussion(Base):
    __tablename__ = "workbench_discussions"
    __table_args__ = (
        allowed("subject_kind", enums.DiscussionSubject),
        UniqueConstraint("skill_id", "subject_kind", "subject_id"),
    )

    discussion_id: Mapped[str] = mapped_column(primary_key=True)
    skill_id: Mapped[str] = mapped_column(ForeignKey("skills.skill_id", ondelete="RESTRICT"))
    subject_kind: Mapped[str]
    subject_id: Mapped[str]


class WorkbenchDiscussionTurn(Base):
    __tablename__ = "workbench_discussion_turns"
    __table_args__ = (
        CheckConstraint("ordinal > 0"),
        allowed("kind", enums.DiscussionKind),
        allowed("state", enums.DiscussionState),
        UniqueConstraint("discussion_id", "ordinal"),
        UniqueConstraint("discussion_id", "actor", "client_id"),
        Index("idx_discussion_turns_pending", "state", "created_at"),
    )

    turn_id: Mapped[str] = mapped_column(primary_key=True)
    discussion_id: Mapped[str] = mapped_column(
        ForeignKey("workbench_discussions.discussion_id", ondelete="CASCADE")
    )
    ordinal: Mapped[int]
    client_id: Mapped[str]
    actor: Mapped[str]
    kind: Mapped[str]
    state: Mapped[str]
    text: Mapped[str]
    owner: Mapped[str | None]
    week_key: Mapped[str]
    evidence_version: Mapped[str]
    request_digest: Mapped[str]
    context: Mapped[dict[str, Any]] = mapped_column(JSONB)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    attempt: Mapped[int] = mapped_column(server_default=sql_text("0"))
    error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=sql_text("now()"))


class ProposalRevision(Base):
    __tablename__ = "workbench_proposal_revisions"
    __table_args__ = (CheckConstraint("revision > 0"),)

    proposal_id: Mapped[str] = mapped_column(
        ForeignKey("improvement_proposals.proposal_id", ondelete="CASCADE"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(primary_key=True)
    turn_id: Mapped[str | None] = mapped_column(
        ForeignKey("workbench_discussion_turns.turn_id", ondelete="RESTRICT"), unique=True
    )
    request_digest: Mapped[str | None]
    actor: Mapped[str | None]
    diff: Mapped[str]
    diff_sha256: Mapped[str]
    target_repo: Mapped[str]
    base_version: Mapped[str]
    target_files: Mapped[list[str]] = mapped_column(ARRAY(Text))
    s8a_receipt_id: Mapped[str | None]
    initial_status: Mapped[str]
    guard: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=sql_text("now()"))
