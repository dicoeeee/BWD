"""Register the original Skill before backfilling its dependent records."""

from pathlib import Path

from alembic import op

revision = "0002_multi_skill_and_tiered_eval"
down_revision = "0001_phase1_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    op.get_bind().exec_driver_sql(sql)


def downgrade() -> None:
    op.get_bind().exec_driver_sql("""
ALTER TABLE legacy_eval.eval_samples DROP COLUMN repo_id, DROP COLUMN project_id,
    DROP COLUMN sample_grade, DROP COLUMN sample_tier;
ALTER TABLE releases DROP COLUMN skill_id;
ALTER TABLE eval_batch_manifests DROP COLUMN selection_policy_json, DROP COLUMN skill_id;
ALTER TABLE s8_check_receipts DROP COLUMN skill_id;
ALTER TABLE improvement_proposals DROP COLUMN skill_id;
ALTER TABLE problem_patterns DROP COLUMN skill_id;
ALTER TABLE healing_tasks DROP COLUMN binding_snapshot_ref,
    DROP COLUMN skill_resolution_source, DROP COLUMN skill_id;
DROP TABLE skill_bindings;
DROP TABLE skills;
""")
