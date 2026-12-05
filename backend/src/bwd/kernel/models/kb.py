from datetime import datetime
from typing import Any

import numpy as np
from numpy.typing import NDArray
from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from bwd.kernel import enums
from bwd.kernel.models.base import Base, allowed


class KbBlob(Base):
    __tablename__ = "kb_blobs"
    __table_args__ = (
        allowed("node_type", enums.KbSnapshotMemberType),
        allowed("status", enums.KbItemStatus),
        Index("idx_kb_blobs_fts", "fts_tsv", postgresql_using="gin"),
        Index(
            "idx_kb_blobs_fp_trgm",
            "fingerprint_text",
            postgresql_using="gin",
            postgresql_ops={"fingerprint_text": "gin_trgm_ops"},
        ),
        Index("idx_kb_blobs_err_fp_gin", "error_fingerprints", postgresql_using="gin"),
        Index(
            "idx_kb_blobs_vec",
            "summary_embedding",
            postgresql_using="hnsw",
            postgresql_ops={"summary_embedding": "vector_cosine_ops"},
        ),
    )

    blob_sha: Mapped[str] = mapped_column(primary_key=True)
    indexer_version: Mapped[str] = mapped_column(primary_key=True)
    node_type: Mapped[str]
    subtype: Mapped[str | None]
    title: Mapped[str] = mapped_column(server_default=text("''"))
    summary: Mapped[str] = mapped_column(server_default=text("''"))
    rendered_markdown: Mapped[str] = mapped_column(server_default=text("''"))
    frontmatter_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'{}'::jsonb")
    )
    category_code: Mapped[str | None]
    scope_level: Mapped[str | None]
    scope_ref: Mapped[str | None]
    status: Mapped[str]
    ai_access: Mapped[bool]
    access_scope: Mapped[str]
    source_lineage_id: Mapped[str | None]
    error_fingerprints: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    fingerprint_text: Mapped[str] = mapped_column(server_default=text("''"))
    fts_tsv: Mapped[str | None] = mapped_column(TSVECTOR)
    summary_embedding: Mapped[NDArray[np.float32] | list[float] | None] = mapped_column(Vector(512))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class KbBlobEdge(Base):
    __tablename__ = "kb_blob_edges"
    __table_args__ = (
        allowed("dst_node_type", enums.KbGraphNodeType),
        allowed("edge_type", enums.KbEdgeType),
        ForeignKeyConstraint(
            ["blob_sha", "indexer_version"],
            ["kb_blobs.blob_sha", "kb_blobs.indexer_version"],
            ondelete="CASCADE",
        ),
        Index("idx_kb_blob_edges_src", "src_ref", "edge_type"),
        Index("idx_kb_blob_edges_dst", "dst_ref", "edge_type"),
    )

    blob_sha: Mapped[str] = mapped_column(primary_key=True)
    indexer_version: Mapped[str] = mapped_column(primary_key=True)
    edge_seq: Mapped[int] = mapped_column(primary_key=True)
    src_ref: Mapped[str]
    dst_ref: Mapped[str]
    dst_node_type: Mapped[str]
    edge_type: Mapped[str]
    properties: Mapped[dict[str, Any]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'{}'::jsonb")
    )
    weight: Mapped[float] = mapped_column(server_default=text("1.0"))


class KbSnapshot(Base):
    __tablename__ = "kb_snapshots"
    __table_args__ = (
        allowed("snapshot_type", enums.KbSnapshotType),
        allowed("build_status", enums.KbSnapshotBuildStatus),
        CheckConstraint(
            "NOT is_active_release OR build_status = 'ready'",
            name="chk_active_snapshot_must_be_ready",
        ),
        Index(
            "idx_kb_snapshots_single_active",
            "is_active_release",
            unique=True,
            postgresql_where=text("is_active_release = TRUE"),
        ),
    )

    snapshot_id: Mapped[str] = mapped_column(primary_key=True)
    repo_commits_digest: Mapped[str] = mapped_column(unique=True)
    repo_commits: Mapped[dict[str, Any]] = mapped_column(JSONB(none_as_null=True))
    shared_commit_sha: Mapped[str]
    snapshot_type: Mapped[str]
    parent_snapshot_id: Mapped[str | None] = mapped_column(
        ForeignKey("kb_snapshots.snapshot_id", ondelete="RESTRICT")
    )
    linked_release_id: Mapped[str | None]
    build_status: Mapped[str] = mapped_column(server_default=text("'building'"))
    build_error: Mapped[str | None]
    is_active_release: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class KbSnapshotBlob(Base):
    __tablename__ = "kb_snapshot_blobs"
    __table_args__ = (
        allowed("node_type", enums.KbSnapshotMemberType),
        allowed("status", enums.KbItemStatus),
        UniqueConstraint("snapshot_id", "repo_id", "node_id"),
        ForeignKeyConstraint(
            ["blob_sha", "indexer_version"],
            ["kb_blobs.blob_sha", "kb_blobs.indexer_version"],
            ondelete="RESTRICT",
        ),
        Index(
            "idx_kb_snap_blobs_filter",
            "snapshot_id",
            "repo_id",
            "ai_access",
            "status",
            "access_scope",
        ),
        Index("idx_kb_snap_blobs_blob", "snapshot_id", "blob_sha", "indexer_version"),
    )

    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("kb_snapshots.snapshot_id", ondelete="CASCADE"), primary_key=True
    )
    repo_id: Mapped[str] = mapped_column(primary_key=True)
    file_path: Mapped[str] = mapped_column(primary_key=True)
    node_id: Mapped[str]
    blob_sha: Mapped[str]
    indexer_version: Mapped[str]
    node_type: Mapped[str]
    status: Mapped[str]
    ai_access: Mapped[bool]
    access_scope: Mapped[str]


class KbVocabSnapshot(Base):
    __tablename__ = "kb_vocab_snapshots"
    __table_args__ = (allowed("node_type", enums.KbVocabNodeType),)

    shared_commit_sha: Mapped[str] = mapped_column(primary_key=True)
    node_id: Mapped[str] = mapped_column(primary_key=True)
    node_type: Mapped[str]
    name: Mapped[str]
    aliases: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    parent_id: Mapped[str | None]
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'{}'::jsonb")
    )


class KbUsageLog(Base):
    __tablename__ = "kb_usage_logs"
    __table_args__ = (
        allowed("case_source_id", enums.CaseSourceId),
        allowed("action", enums.KbToolAction),
        CheckConstraint(
            "case_source_id = 'corp-wiki' OR snapshot_id IS NOT NULL",
            name="chk_kb_usage_snapshot_required_for_bwd",
        ),
        Index("idx_kb_usage_budget", "run_id", "failure_object_key", "created_at"),
    )

    log_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[str | None]
    failure_object_key: Mapped[str] = mapped_column(server_default=text("'default'"))
    case_source_id: Mapped[str] = mapped_column(server_default=text("'bwd-kb'"))
    budget_started_at: Mapped[datetime | None]
    snapshot_id: Mapped[str | None]
    product_id: Mapped[str]
    project_id: Mapped[str | None]
    action: Mapped[str]
    query_text: Mapped[str | None]
    filters: Mapped[dict[str, Any]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'{}'::jsonb")
    )
    seed_node_ids: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    expanded_node_ids: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    returned_case_ids: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    read_node_ids: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    counted_as_search: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    counted_as_doc_read: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    latency_ms: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class KbNodeStats(Base):
    __tablename__ = "kb_node_stats"

    repo_id: Mapped[str] = mapped_column(primary_key=True)
    node_id: Mapped[str] = mapped_column(primary_key=True)
    hit_30d: Mapped[int] = mapped_column(server_default=text("0"))
    read_30d: Mapped[int] = mapped_column(server_default=text("0"))
    fail_after_read_30d: Mapped[int] = mapped_column(server_default=text("0"))
    stale_alert: Mapped[bool] = mapped_column(server_default=text("FALSE"))
    last_hit_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class KbWikiMigrationBatch(Base):
    __tablename__ = "kb_wiki_migration_batches"
    __table_args__ = (allowed("status", enums.WikiMigrationBatchStatus),)

    batch_id: Mapped[str] = mapped_column(primary_key=True)
    product_id: Mapped[str]
    total_pages: Mapped[int] = mapped_column(server_default=text("0"))
    sample_size: Mapped[int] = mapped_column(server_default=text("0"))
    sampled_checked: Mapped[int] = mapped_column(server_default=text("0"))
    sampled_passed: Mapped[int] = mapped_column(server_default=text("0"))
    reject_threshold: Mapped[float] = mapped_column(server_default=text("0.85"))
    status: Mapped[str] = mapped_column(server_default=text("'importing'"))
    created_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))


class KbWikiMigration(Base):
    __tablename__ = "kb_wiki_migrations"
    __table_args__ = (
        allowed("review_status", enums.WikiMigrationReviewStatus),
        UniqueConstraint("batch_id", "wiki_page_id", "target_repo_id", "target_node_id"),
        Index(
            "idx_kb_wiki_mig_target_latest",
            "target_repo_id",
            "target_node_id",
            text("updated_at DESC"),
        ),
    )

    migration_id: Mapped[str] = mapped_column(primary_key=True)
    product_id: Mapped[str]
    batch_id: Mapped[str] = mapped_column(
        ForeignKey("kb_wiki_migration_batches.batch_id", ondelete="RESTRICT")
    )
    wiki_page_id: Mapped[str]
    wiki_revision: Mapped[str | None]
    source_url: Mapped[str]
    source_content_sha256: Mapped[str]
    source_content_uri: Mapped[str | None]
    source_anchor: Mapped[str | None]
    target_repo_id: Mapped[str]
    target_node_id: Mapped[str]
    target_file_path: Mapped[str]
    last_applied_commit: Mapped[str | None]
    last_applied_blob_sha: Mapped[str | None]
    draft_markdown: Mapped[str]
    extracted_edges: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB(none_as_null=True), server_default=text("'[]'::jsonb")
    )
    confidence: Mapped[float] = mapped_column(server_default=text("0.0"))
    review_status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    target_branch: Mapped[str | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
