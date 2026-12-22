import json
import os
import subprocess
import sys

import pytest
from seed_fixtures import configure_seed_copy, run_seed
from sqlalchemy import text

from bwd.kernel.settings import ROOT, Settings


def snapshot(engine):
    with engine.connect() as db:
        return {
            table: db.exec_driver_sql(f"SELECT to_jsonb(t) FROM {table} t ORDER BY 1").all()
            for table in (
                "problem_patterns",
                "improvement_proposals",
                "sync_cursors",
                "healing_tasks",
                "attribution_cards",
            )
        }


@pytest.mark.parametrize("owner", ["external", "ci-self-healing"])
@pytest.mark.parametrize("args", [(), ("--reset",)])
def test_pattern_collision(demo_targets, tmp_path, monkeypatch, owner, args):
    engine, store, bucket = demo_targets
    monkeypatch.setenv("BWD_SEED_PROFILE", "multi")
    repos = configure_seed_copy(tmp_path, monkeypatch)
    row = json.loads((ROOT / "fixtures/ba_and_mr_samples/patterns.json").read_text())[0]
    with engine.begin() as db:
        db.exec_driver_sql("""INSERT INTO skills(skill_id,display_name,
            platform_a_name,git_repo_id,skill_dir,supported_entry_scenarios)
            VALUES ('external','External','external','mini_skill_repo','pkg',
            ARRAY['mr_pipeline'])""")
        db.execute(
            text("""INSERT INTO problem_patterns(pattern_id,skill_id,title,primary_category,
            representative_fingerprint,attribution_type,improvement_layer,occurrences_4w)
            VALUES (:pattern_id,:owner,:title,:primary_category,:representative_fingerprint,
                    :attribution_type,:improvement_layer,711)"""),
            row | dict(owner=owner),
        )
        db.execute(
            text("""INSERT INTO improvement_proposals(proposal_id,pattern_id,skill_id,
            week_key,title,improvement_layer,risk_level,git_diff_text)
            VALUES ('external-proposal',:pattern_id,:owner,'2026-W48','External','skill','low',
            'external')"""),
            row | dict(owner=owner),
        )
    before = snapshot(engine)
    result = run_seed(repos, *args)
    assert result.returncode and "Demo seed collision: PAT-DEMO-001" in result.stderr
    assert snapshot(engine) == before
    assert not repos.exists() and not list(store.list_objects(bucket))


def test_adopt_preclaim_patterns(demo_targets, tmp_path, monkeypatch):
    engine, _, _ = demo_targets
    repos = configure_seed_copy(tmp_path, monkeypatch)
    monkeypatch.setenv("BWD_SEED_PROFILE", "multi")
    old = tmp_path / "baseline"
    old.mkdir()
    archive = subprocess.check_output(
        ["git", "archive", "5a1df2d", "scripts", "backend/src"], cwd=ROOT
    )
    subprocess.run(["tar", "-xf", "-", "-C", old], input=archive, check=True)
    subprocess.run(
        [sys.executable, old / "scripts/seed_demo.py"],
        check=True,
        cwd=old,
        env={
            **os.environ,
            "PYTHONPATH": str(old / "backend/src"),
            "BWD_DEMO_GIT_DIR": str(repos),
            # The archived checkout reads its own .env. Reuse the fixture bucket's endpoint.
            "BWD_STORAGE_ENDPOINT": Settings().storage_url,
        },
    )
    for args in [(), (), ("--reset",)]:
        result = run_seed(repos, *args)
        assert result.returncode == 0, result.stderr[-1200:]
        with engine.connect() as db:
            claims = db.execute(
                text("""SELECT job_name,cursor FROM sync_cursors
                WHERE job_name LIKE 'bwd.seed.multi:pattern:%'""")
            ).all()
            assert len(claims) == 8 and all(value for _, value in claims)
