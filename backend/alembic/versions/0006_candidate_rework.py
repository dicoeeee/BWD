"""Record the candidate disposition and preserve completed evaluation attempts."""

from alembic import op

revision = "0006_candidate_rework"
down_revision = "0005_proposal_revisions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE s8_check_receipts ADD COLUMN returned_for_rework_json JSONB")
    op.execute(
        "ALTER TABLE eval_batch_manifests ADD COLUMN retry_of_batch_id TEXT UNIQUE "
        "REFERENCES eval_batch_manifests(batch_run_id)"
    )
    op.execute("ALTER TABLE eval_batch_manifests ADD COLUMN archived_runs_json JSONB")


def downgrade() -> None:
    op.drop_column("eval_batch_manifests", "archived_runs_json")
    op.drop_column("eval_batch_manifests", "retry_of_batch_id")
    op.drop_column("s8_check_receipts", "returned_for_rework_json")
