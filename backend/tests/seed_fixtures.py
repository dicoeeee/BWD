"""Seed inputs and replay checks shared by the real demo integration tests."""

import json
import os
import shutil
import subprocess
import sys
from io import BytesIO
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.apps.bootstrap import (
    build_auth,
    build_kb,
)
from bwd.kernel.enums import PostAdoptionLabel, SignalTagBase
from bwd.kernel.models.workbench import AttributionCard
from bwd.kernel.settings import ROOT, Settings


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


def run_seed(tmp_path: Path, *args: str, mode: str = "mock") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, ROOT / "scripts/seed_demo.py", *args],
        env={
            **os.environ,
            "BWD_DEMO_GIT_DIR": str(tmp_path),
            "BWD_ADAPTER_MODE": mode,
            "BWD_KB_GIT_ADAPTER": "local_bare",
        },
        capture_output=True,
        text=True,
    )


def assert_seed_replays_and_restores(tmp_path: Path, demo_targets, monkeypatch) -> None:
    engine, client, bucket = demo_targets
    monkeypatch.setenv("BWD_DEMO_GIT_DIR", str(tmp_path))
    subprocess.run(["make", "seed"], cwd=ROOT, check=True)
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "bwd-kb-alpha.git",
        "bwd-kb-beta.git",
        "bwd-kb-shared.git",
        "enterprise-configs.git",
        "mini_skill_repo.git",
    ]
    git = ["git", "--git-dir", str(tmp_path / "bwd-kb-shared.git")]

    def call(*args: str, data: str = "") -> str:
        return subprocess.check_output([*git, *args], input=data, text=True).strip()

    original = call("rev-parse", "main")
    with engine.connect() as conn:
        assert_full_demo(conn)
        snapshot = conn.exec_driver_sql(
            "SELECT snapshot_id FROM kb_snapshots WHERE is_active_release AND build_status='ready'"
        ).scalar_one()
        patterns = conn.exec_driver_sql("SELECT status FROM problem_patterns").scalars().all()
        assert len(patterns) == 8 and len(set(patterns)) >= 5
    settings = Settings(demo_git_dir=tmp_path)
    caller = build_auth(settings).resolve_caller({"x-bwd-user": "alpha"})
    item = build_kb(settings, engine=engine).item(caller, "bwd-kb-shared", "CASE-0001", None)
    assert item.snapshot_id == snapshot
    assert any(edge.dst_ref == "pat:PAT-DEMO-001" for edge in item.graph.edges)
    assert "relations/cross_links.yaml" in call("ls-tree", "-r", "--name-only", "main")
    assert (
        call("show", "main:relations/cross_links.yaml")
        == (ROOT / "fixtures/kb_repos/bwd-kb-shared/relations/cross_links.yaml").read_text().strip()
    )
    tree = call("mktree")
    commit = call(
        "-c",
        "user.name=BWD",
        "-c",
        "user.email=test@localhost",
        "-c",
        "commit.gpgSign=false",
        "commit-tree",
        tree,
        "-m",
        "demo",
    )
    call("update-ref", "refs/heads/main", commit)
    call("update-ref", "refs/heads/keep", commit)
    with engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO sync_cursors (job_name,cursor) VALUES ('keep','v1')")
        conn.exec_driver_sql("UPDATE healing_tasks SET skill_version='custom'")
    client.put_object(bucket, "keep", BytesIO(b"untouched"), 9)
    key = "demo/beta/candidate.diff"
    with Session(engine) as db, db.begin():
        sampled = db.scalars(
            select(AttributionCard).where(
                AttributionCard.sampled_for_audit_week == "2026-W48",
                AttributionCard.human_audit_accurate.is_(True),
            )
        ).first()
        assert sampled is not None
        reviewed_id = sampled.card_id
        original_refs = sampled.evidence_refs
    before = client.stat_object(bucket, key)
    client.put_object(bucket, key, BytesIO(b"edit"), 4)
    run_seed(tmp_path).check_returncode()
    with Session(engine) as db:
        corrected = db.get_one(AttributionCard, reviewed_id)
        assert corrected.sampled_for_audit_week == "2026-W48"
        assert corrected.evidence_refs != original_refs and corrected.human_audit_accurate is None
    assert call("rev-parse", "main") == commit
    assert call("rev-parse", "refs/bwd/seed") == original
    with engine.connect() as conn:
        assert_full_demo(conn)
        assert conn.exec_driver_sql("SELECT snapshot_id FROM kb_snapshots").scalar_one() == snapshot
        assert (
            conn.exec_driver_sql("SELECT DISTINCT skill_version FROM healing_tasks").scalar_one()
            == "custom"
        )
    assert client.stat_object(bucket, key).size == 4
    run_seed(tmp_path, "--reset").check_returncode()
    assert call("rev-parse", "keep") == commit
    assert call("rev-parse", "main") == original
    with engine.connect() as conn:
        assert_full_demo(conn)
        claims = {
            f"bwd.seed.multi:pattern:{key}": stamp.isoformat()
            for key, stamp in conn.exec_driver_sql(
                "SELECT pattern_id,created_at FROM problem_patterns"
            )
        }
        assert len(claims) == 8
        assert dict(conn.exec_driver_sql("SELECT job_name, cursor FROM sync_cursors").all()) == {
            **claims,
            "keep": "v1",
            "kb.compose": snapshot,
        }
        roots = conn.exec_driver_sql(
            "SELECT product_id,skill_version FROM healing_tasks WHERE healing_task_id "
            "IN ('demo-alpha','demo-beta','demo-gamma')"
        ).all()
        assert sorted(roots) == [("alpha", "demo-1"), ("beta", "demo-1"), ("gamma", "demo-1")]
        assert (
            conn.exec_driver_sql(
                "SELECT count(*) FROM healing_tasks WHERE cardinality(signal_tags)=0"
            ).scalar_one()
            == 0
        )
        assert (
            conn.exec_driver_sql(
                "SELECT post_adoption_label FROM healing_tasks WHERE healing_task_id='demo-beta'"
            ).scalar_one()
            == "ACCEPTED_CLICK"
        )
        assert (
            conn.exec_driver_sql(
                "SELECT count(*) FROM healing_tasks WHERE skill_version='custom'"
            ).scalar_one()
            == 0
        )
        tags = conn.exec_driver_sql(
            "SELECT DISTINCT unnest(signal_tags) FROM healing_tasks"
        ).scalars()
        assert {t.partition("@")[0] for t in tags} == set(SignalTagBase)
        labels = conn.exec_driver_sql(
            "SELECT DISTINCT post_adoption_label FROM healing_tasks"
        ).scalars()
        assert set(labels) == set(PostAdoptionLabel)
        commands = conn.exec_driver_sql(
            "SELECT DISTINCT repro_env_meta->>'repro_build_cmd' FROM healing_tasks"
        ).scalars()
        assert {
            "mvn verify",
            "cmake --build build && ctest --test-dir build",
            "go test ./...",
            "uv sync --locked && uv run pytest",
        } <= set(commands)
        assert (
            conn.exec_driver_sql(
                "SELECT count(*) FROM healing_tasks WHERE case_source_type='bwd_kb' "
                "AND release_id IS NOT NULL AND bwd_snapshot_id IS NOT NULL"
            ).scalar_one()
            > 0
        )
        assert (
            conn.exec_driver_sql(
                "SELECT count(*) FROM mr_backfill_events "
                "WHERE jsonb_array_length(repo_diff_ranges)>1 "
                "AND human_modified_files->0->>'path'='pom.xml' "
                "AND human_modified_files->1->>'path'='pom.xml'"
            ).scalar_one()
            > 0
        )
        assert dict(
            conn.exec_driver_sql(
                "SELECT status, count(*) FROM legacy_eval.eval_samples GROUP BY status"
            ).all()
        ) == {"active": 96, "draft_unverified": 2, "suspect_defect": 2, "excluded": 1}
        assert (
            conn.exec_driver_sql(
                "SELECT count(*) FROM legacy_eval.eval_sample_versions "
                "WHERE sample_id != 'demo-gate-policy'"
            ).scalar_one()
            == 100
        )
        assert (
            conn.exec_driver_sql(
                "SELECT candidate_diff_uri FROM healing_tasks WHERE healing_task_id='demo-beta'"
            ).scalar_one()
            == f"s3://{bucket}/{key}"
        )
    assert client.stat_object(bucket, key).etag == before.etag
    assert client.stat_object(bucket, "keep").size == 9
    for path in (ROOT / "fixtures/ba_and_mr_samples").glob("*/*"):
        if path.name == ".DS_Store":
            continue
        response = client.get_object(bucket, f"demo/{path.parent.name}/{path.name}")
        try:
            assert response.read() == path.read_bytes()
        finally:
            response.close()
            response.release_conn()
