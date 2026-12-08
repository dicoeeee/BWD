"""Explicit per-test inputs for the real demo seed entry points."""

import json
import shutil

from bwd.kernel.settings import ROOT


def configure_seed_copy(tmp_path, monkeypatch, *, weekly_volume=None):
    # Each new path gets its own load_history() cache entry, including in the HTTP process.
    fixtures = shutil.copytree(ROOT / "fixtures", tmp_path / "fixtures")
    history = fixtures / "collector_history.json"
    if weekly_volume is None:
        history.unlink()
    else:
        data = json.loads(history.read_bytes())
        data["weekly_volume"] = weekly_volume
        history.write_text(json.dumps(data, ensure_ascii=False))
    repos = tmp_path / "repos"
    monkeypatch.setenv("BWD_FIXTURES_DIR", str(fixtures))
    monkeypatch.setenv("BWD_DEMO_GIT_DIR", str(repos))
    return repos


def assert_full_demo(conn):
    for table, expected in {
        "healing_tasks": 363,
        "healing_rounds": 409,
        "mr_backfill_events": 363,
        "attribution_cards": 363,
        "kb_snapshot_blobs": 49,
        "problem_patterns": 8,
    }.items():
        assert conn.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar_one() == expected, table
    weeks = dict(
        conn.exec_driver_sql(
            """SELECT to_char(task_started_at AT TIME ZONE 'UTC', 'IYYY-"W"IW'), count(*)
               FROM healing_tasks GROUP BY 1"""
        ).all()
    )
    assert weeks == {"2026-W44": 48, "2026-W45": 62, "2026-W46": 77, "2026-W47": 80, "2026-W48": 96}
    queues = dict(
        conn.exec_driver_sql(
            "SELECT sampled_for_audit_week, count(*) FROM attribution_cards "
            "WHERE sampled_for_audit_week IS NOT NULL GROUP BY 1"
        ).all()
    )
    assert queues == dict.fromkeys(weeks, 20)
    frozen = conn.exec_driver_sql(
        "SELECT sample_manifest FROM legacy_eval.eval_dataset_releases "
        "WHERE dataset_version='ds-v1.0'"
    ).scalar_one()
    assert len(frozen) == len({row["sample_id"] for row in frozen}) == 96
    assert (
        conn.exec_driver_sql(
            "SELECT gate_status FROM eval_batch_manifests WHERE batch_run_id='demo-gate-09'"
        ).scalar_one()
        == "PENDING_REVIEW"
    )
