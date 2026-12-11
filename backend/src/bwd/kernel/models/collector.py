from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from bwd.kernel import enums
from bwd.kernel.models.base import Base, allowed


class SyncCursor(Base):
    __tablename__ = "sync_cursors"

    job_name: Mapped[str] = mapped_column(primary_key=True)
    cursor: Mapped[str | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class HealingTask(Base):
    __tablename__ = "healing_tasks"
    __table_args__ = (
        CheckConstraint(
            "skill_resolution_source IN ('ba_explicit','binding_resolved','legacy_default')",
            name="chk_skill_resolution",
        ),
        Index("idx_healing_tasks_skill_id", "skill_id"),
        CheckConstraint(
            "bwd_snapshot_id IS NULL OR lower(bwd_snapshot_id) <> 'wiki'",
            name="chk_bwd_snapshot_not_wiki",
        ),
        CheckConstraint(
            "case_source_type NOT IN ('corp_wiki', 'unqueried') OR bwd_snapshot_id IS NULL",
            name="chk_unqueried_or_wiki_has_no_bwd_snapshot",
        ),
        CheckConstraint(
            "(diff_extract_status = 'extracted' AND candidate_diff_uri IS NOT NULL)"
            " OR (diff_extract_status IN ('not_applicable_skip', 'failed_missing') "
            "AND candidate_diff_uri IS NULL)",
            name="chk_diff_uri_matches_extract_status",
        ),
        Index("idx_healing_tasks_release", "release_id", "task_started_at"),
        Index("idx_healing_tasks_product", "product_id", text("task_started_at DESC")),
        Index("idx_healing_tasks_lineage", "lineage_id"),
        Index("idx_healing_tasks_signals_gin", "signal_tags", postgresql_using="gin"),
    )

    healing_task_id: Mapped[str] = mapped_column(primary_key=True)
    product_id: Mapped[str]
    project_id: Mapped[str]
    lineage_id: Mapped[str]
    entry_scenario: Mapped[str]
    log_source: Mapped[str]
    skill_runtime_context: Mapped[str]
    repo_id: Mapped[str | None]
    mr_iid: Mapped[str | None]
    mr_ref: Mapped[str | None]
    repo_baselines: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'[]'::jsonb")
    )
    skill_version: Mapped[str]
    release_id: Mapped[str | None]
    case_source_type: Mapped[str]
    bwd_snapshot_id: Mapped[str | None]
    outer_final_status: Mapped[str]
    diff_extract_status: Mapped[str]
    candidate_diff_uri: Mapped[str | None]
    repro_env_meta: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    ba_source_id: Mapped[str | None]
    ba_updated_at: Mapped[datetime | None]
    signal_tags: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    post_adoption_label: Mapped[str] = mapped_column(server_default=text("'N/A'"))
    task_started_at: Mapped[datetime]
    task_finished_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    skill_id: Mapped[str] = mapped_column(
        ForeignKey("skills.skill_id", ondelete="RESTRICT"), server_default=text("'ci-self-healing'")
    )
    skill_resolution_source: Mapped[str] = mapped_column(server_default=text("'legacy_default'"))
    binding_snapshot_ref: Mapped[str | None]


class HealingRound(Base):
    __tablename__ = "healing_rounds"
    __table_args__ = (CheckConstraint("round_no >= 1"),)

    healing_task_id: Mapped[str] = mapped_column(
        ForeignKey("healing_tasks.healing_task_id", ondelete="CASCADE"), primary_key=True
    )
    round_no: Mapped[int] = mapped_column(primary_key=True)
    invocation_id: Mapped[str] = mapped_column(unique=True)
    scheduler_exit_reason: Mapped[str]
    agent_report_outcome: Mapped[str | None]
    report_missing: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    outer_verify_run_id: Mapped[str | None]
    outer_verify_status: Mapped[str | None]
    candidate_fingerprint: Mapped[str | None]
    artifacts_uris: Mapped[dict[str, Any]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'{}'::jsonb")
    )
    parsed_report_sections: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    prev_round_memory_summary: Mapped[str | None]
    case_access_records: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'[]'::jsonb")
    )
    duration_sec: Mapped[int | None]
    token_usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class RoundAttempt(Base):
    __tablename__ = "round_attempts"
    __table_args__ = (CheckConstraint("attempt_idx >= 1"),)

    invocation_id: Mapped[str] = mapped_column(
        ForeignKey("healing_rounds.invocation_id", ondelete="CASCADE"), primary_key=True
    )
    attempt_idx: Mapped[int] = mapped_column(primary_key=True)
    candidate_fingerprint: Mapped[str | None]
    local_verify_result: Mapped[str | None]
    decision_control: Mapped[str | None]
    evidence_ref: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class RoundClassification(Base):
    __tablename__ = "round_classifications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["healing_task_id", "round_no"],
            ["healing_rounds.healing_task_id", "healing_rounds.round_no"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("healing_task_id", "round_no", "failure_object_idx"),
        Index("idx_round_cls_primary_cat", "primary_category"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    healing_task_id: Mapped[str]
    round_no: Mapped[int]
    failure_object_idx: Mapped[int] = mapped_column(server_default=text("1"))
    profile_id: Mapped[str]
    profile_version: Mapped[str]
    initial_path: Mapped[str | None]
    final_path: Mapped[str]
    primary_category: Mapped[str]
    all_categories: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    selected_disposition: Mapped[str]
    policy_banned: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class MrBackfillEvent(Base):
    __tablename__ = "mr_backfill_events"
    __table_args__ = (allowed("mr_state", enums.MrLifecycleState),)

    healing_task_id: Mapped[str] = mapped_column(
        ForeignKey("healing_tasks.healing_task_id", ondelete="CASCADE"), primary_key=True
    )
    repo_id: Mapped[str]
    mr_iid: Mapped[str]
    mr_ref: Mapped[str]
    mr_state: Mapped[str] = mapped_column(server_default=text("'open'"))
    click_apply_event: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    click_apply_at: Mapped[datetime | None]
    candidate_fingerprint: Mapped[str | None]
    failed_commit_sha: Mapped[str | None]
    green_commit_sha: Mapped[str | None]
    merged_commit_sha: Mapped[str | None]
    merged_at: Mapped[datetime | None]
    reverted_event: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    reverted_at: Mapped[datetime | None]
    repo_diff_ranges: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'[]'::jsonb")
    )
    human_net_diff_uri: Mapped[str | None]
    human_modified_files: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'[]'::jsonb")
    )
    candidate_modified_files: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'[]'::jsonb")
    )
    diff_similarity_score: Mapped[float | None]
    last_synced_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
