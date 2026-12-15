from datetime import timedelta

from fastapi.testclient import TestClient
from release_support import API, REVIEW, checked
from sqlalchemy.orm import Session
from workbench_fixtures import MONDAY, task

from bwd.apps.api.main import create_app
from bwd.kernel.models import KbSnapshot, Release, Skill
from bwd.kernel.settings import Settings
from bwd.kernel.skills import DEFAULT_SKILL


def test_live_window(engine, monkeypatch):
    monkeypatch.setenv("BWD_DATABASE_URL", engine.url.render_as_string(hide_password=False))

    def release(db, key, skill, days, snap):
        db.add(
            Release(
                release_id=key,
                release_kind="standard",
                status="completed",
                skill_id=skill,
                activated_at=MONDAY + timedelta(days=days),
                created_by="reviewer",
                target_skill_version="v1",
                target_snapshot_id=snap,
                expected_old_snapshot_id="K1",
                precondition_receipt_json={"kb_changed": snap != "K1"},
            )
        )

    with Session(engine) as db, db.begin():
        db.add(
            Skill(
                skill_id="B",
                platform_a_name="bb",
                display_name="B",
                git_repo_id="x",
                skill_dir="x",
                supported_entry_scenarios=["mr_pipeline"],
                access_scope="product:beta",
            )
        )
        for k in ("K1", "K2"):
            db.add(
                KbSnapshot(
                    snapshot_id=k,
                    repo_commits_digest=k,
                    repo_commits={},
                    shared_commit_sha=k,
                    snapshot_type="released",
                    build_status="ready",
                )
            )
        db.flush()
        release(db, "R1", DEFAULT_SKILL, 0, "K1")
        release(db, "B2", "B", 3, "K2")
        task(db, "wiki", days=1).case_source_type = "corp_wiki"
        task(db, "unqueried", days=2).lineage_id = "lin_wiki"
        task(db, "old", version="other", days=2)
        task(db, "transition", version="other").task_started_at = MONDAY + timedelta(minutes=30)
        after = task(db, "after", days=7)
        after.case_source_type, after.bwd_snapshot_id = "bwd_kb", "K2"
        task(db, "late", days=15)
        task(db, "wrong", release="other", days=1)
    with TestClient(create_app(Settings(live_obs_min_lineages=4)), headers=REVIEW) as client:
        url = API + "/R1/live-observation"
        result = checked(client.get(url), "observation")
        assert result["net_exposure_days"] == 14
        assert result["effective_lineages"] == 3 and result["low_sample_warning"]
        assert result["unqueried_ratio"] == 0.5 and result["task_count"] == 4
        assert result["excluded_mismatches"] == 1 and result["mismatch_alert"]
        assert result["mismatch_count"] == 1
        assert [e["release_id"] for e in result["kb_confounding_events"]] == ["B2"]
        assert client.get(API + "/B2", headers={"x-bwd-user": "alpha"}).status_code == 404
        with Session(engine) as db, db.begin():
            release(db, "R2", DEFAULT_SKILL, 6, "K2")
        assert checked(client.get(url))["net_exposure_days"] == 6
