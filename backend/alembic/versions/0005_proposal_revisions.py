"""Append-only content revisions for formal proposal review."""

from alembic import op

revision = "0005_proposal_revisions"
down_revision = "0004_workbench_discussions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE workbench_proposal_revisions (
    proposal_id TEXT NOT NULL REFERENCES improvement_proposals(proposal_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK (revision > 0),
    turn_id TEXT UNIQUE REFERENCES workbench_discussion_turns(turn_id) ON DELETE RESTRICT,
    request_digest TEXT,
    actor TEXT,
    diff TEXT NOT NULL,
    diff_sha256 TEXT NOT NULL,
    target_repo TEXT NOT NULL,
    base_version TEXT NOT NULL,
    target_files TEXT[] NOT NULL,
    s8a_receipt_id TEXT,
    initial_status TEXT NOT NULL,
    guard JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (proposal_id, revision)
);
""")


def downgrade() -> None:
    op.drop_table("workbench_proposal_revisions")
