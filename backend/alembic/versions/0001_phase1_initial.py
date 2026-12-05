"""Install the frozen Phase 1 DDL. Future revisions must leave this snapshot intact."""

from pathlib import Path

from alembic import op
from sqlalchemy import DDL

revision = "0001_phase1_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL search_path = public")
    # Use DDL so colon-prefixed text in the frozen SQL cannot become a bind parameter.
    sql = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    op.execute(DDL(sql))  # type: ignore[no-untyped-call]  # SQLAlchemy 2 DDL.__init__


def downgrade() -> None:
    # Drop only known tables, children first. No CASCADE, no extension removal.
    for table in (
        "release_audit_events",
        "releases",
        "s8_check_receipts",
        "improvement_proposals",
        "attribution_cards",
        "problem_patterns",
        "eval_fake_fix_findings",
        "eval_batch_manifests",
        "kb_wiki_migrations",
        "kb_wiki_migration_batches",
        "kb_node_stats",
        "kb_usage_logs",
        "kb_vocab_snapshots",
        "kb_snapshot_blobs",
        "kb_snapshots",
        "kb_blob_edges",
        "kb_blobs",
        "mr_backfill_events",
        "round_classifications",
        "round_attempts",
        "healing_rounds",
        "healing_tasks",
        "sync_cursors",
    ):
        op.drop_table(table, schema="public")
    for table in ("eval_runs", "eval_dataset_releases", "eval_sample_versions", "eval_samples"):
        op.drop_table(table, schema="legacy_eval")
    op.execute("DROP SCHEMA legacy_eval RESTRICT")
