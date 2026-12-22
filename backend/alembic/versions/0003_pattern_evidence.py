"""Keep human evidence judgements independent of weekly attribution sampling."""

from alembic import op

revision = "0003_pattern_evidence"
down_revision = "0002_multi_skill_and_tiered_eval"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE pattern_evidence_reviews (
    card_id TEXT NOT NULL REFERENCES attribution_cards (card_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    pattern_id TEXT NOT NULL REFERENCES problem_patterns (pattern_id) ON DELETE RESTRICT,
    source_version TEXT NOT NULL,
    verdict TEXT NOT NULL CHECK (verdict IN ('supports', 'refutes', 'pending')),
    note TEXT NOT NULL,
    reviewed_by TEXT NOT NULL,
    archive JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (card_id, revision)
);
""")


def downgrade() -> None:
    op.drop_table("pattern_evidence_reviews")
