"""An incompatible demo must be refused before the first seed transaction can publish."""

import hashlib

import pytest
from seed_fixtures import configure_seed_copy, run_seed
from sqlalchemy import text

from bwd.apps.bootstrap import build_evaluation
from bwd.kernel.settings import Settings
from bwd.ports.eval_service import EvalSamplePatchRequest, SampleWriteScope

ERROR = "检测到不兼容旧草稿演示数据，请使用干净演示库重新初始化"
TARGET = "demo-tier-alpha-project"


def checkpoint(engine, repos, storage, bucket):
    with engine.connect() as db:
        state = {
            "pattern_claims": db.scalar(
                text(
                    "SELECT count(*) FROM sync_cursors "
                    "WHERE job_name LIKE 'bwd.seed.multi:pattern:%'"
                )
            ),
            "target_version": db.scalar(
                text("SELECT current_version FROM legacy_eval.eval_samples WHERE sample_id=:key"),
                {"key": TARGET},
            ),
        }
        for table in (
            "sync_cursors",
            "problem_patterns",
            "improvement_proposals",
            "s8_check_receipts",
            "eval_batch_manifests",
            "legacy_eval.eval_runs",
            "legacy_eval.eval_sample_versions",
        ):
            state[table] = db.exec_driver_sql(
                "SELECT md5(string_agg(t.xmin::text || to_jsonb(t)::text, '' "
                f"ORDER BY to_jsonb(t)::text)) FROM {table} t"
            ).scalar_one()
    files = [
        (
            str(path.relative_to(repos)),
            path.stat().st_mtime_ns,
            hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None,
        )
        for path in sorted(repos.rglob("*"))
    ]
    objects = [
        (item.object_name, item.etag, item.last_modified, item.size)
        for item in storage.list_objects(bucket, recursive=True)
    ]
    state["git"] = hashlib.sha256(repr(files).encode()).hexdigest()
    state["bucket"] = hashlib.sha256(repr(objects).encode()).hexdigest()
    return state


@pytest.mark.parametrize("args", [(), ("--reset",)], ids=["seed", "demo-reset"])
def test_incompatible_demo_is_read_only(demo_targets, tmp_path, monkeypatch, args):
    engine, storage, bucket = demo_targets
    monkeypatch.setenv("BWD_SEED_PROFILE", "multi")
    repos = configure_seed_copy(tmp_path, monkeypatch)
    run_seed(repos).check_returncode()
    # Restore the pre-claim pattern cohort and a sample head that reset would rewrite.
    build_evaluation(Settings(), engine=engine).service.patch_sample(
        TARGET,
        EvalSamplePatchRequest(eval_category_code="build/toolchain"),
        actor=SampleWriteScope(is_bwd_reviewer=True),
    )
    with engine.begin() as db:
        db.execute(text("DELETE FROM sync_cursors WHERE job_name LIKE 'bwd.seed.multi:pattern:%'"))
        db.exec_driver_sql("UPDATE problem_patterns SET created_at='2026-12-01T00:00:00Z'")
        db.exec_driver_sql("""UPDATE improvement_proposals SET recommended_eval_tags=
            recommended_eval_tags || '{"policy_migrations":[]}'::jsonb,
            modifies_profile_disposition=false, affected_eval_sample_ids='{}'
            WHERE proposal_id='demo-11b-local-handoff'""")
        db.exec_driver_sql("""UPDATE s8_check_receipts SET check_summary_json=
            check_summary_json || '{"policy_migrations":[]}'::jsonb
            WHERE receipt_id=(SELECT s8b_receipt_id FROM eval_batch_manifests
                              WHERE batch_run_id='demo-gate-11b')""")
    before = checkpoint(engine, repos, storage, bucket)
    assert before["pattern_claims"] == 0 and before["target_version"] == 3
    result = run_seed(repos, *args)
    after = checkpoint(engine, repos, storage, bucket)
    print(
        "before", before, "after", after, "exit", result.returncode, result.stderr.splitlines()[-1:]
    )
    assert result.returncode != 0
    assert before == after
    assert ERROR in result.stderr
