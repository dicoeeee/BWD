"""Persist addressable review conversations and idempotent turns."""

from alembic import op

revision = "0004_workbench_discussions"
down_revision = "0003_pattern_evidence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE workbench_discussions (
    discussion_id TEXT PRIMARY KEY,
    skill_id TEXT NOT NULL REFERENCES skills(skill_id) ON DELETE RESTRICT,
    subject_kind TEXT NOT NULL CHECK (subject_kind IN ('pattern', 'proposal')),
    subject_id TEXT NOT NULL,
    UNIQUE (skill_id, subject_kind, subject_id)
);

CREATE TABLE workbench_discussion_turns (
    turn_id TEXT PRIMARY KEY,
    discussion_id TEXT NOT NULL REFERENCES workbench_discussions(discussion_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal > 0),
    client_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('question','constraint','draft',
        'awaiting_evidence','no_change','external','reopen')),
    state TEXT NOT NULL CHECK (state IN ('queued','running','completed','interrupted')),
    text TEXT NOT NULL,
    owner TEXT,
    week_key TEXT NOT NULL,
    evidence_version TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    context JSONB NOT NULL,
    result JSONB,
    attempt INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (discussion_id, ordinal),
    UNIQUE (discussion_id, actor, client_id)
);
CREATE INDEX idx_discussion_turns_pending ON workbench_discussion_turns(state, created_at);
""")


def downgrade() -> None:
    op.drop_table("workbench_discussion_turns")
    op.drop_table("workbench_discussions")
