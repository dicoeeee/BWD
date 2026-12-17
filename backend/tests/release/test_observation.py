from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from release_support import API, REVIEW, checked
from sqlalchemy.orm import Session
from workbench_fixtures import MONDAY, task

from bwd.apps.api.main import create_app
from bwd.kernel.models import KbSnapshot, Release, ReleaseAuditEvent, Skill
from bwd.kernel.settings import Settings
from bwd.kernel.skills import DEFAULT_SKILL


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


def setup_window(engine):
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


def test_live_window(engine, monkeypatch):
    monkeypatch.setenv("BWD_DATABASE_URL", engine.url.render_as_string(hide_password=False))

    setup_window(engine)
    with Session(engine) as db, db.begin():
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
        assert len(result["daily"]) == 14
        assert sum(d["tasks"] for d in result["daily"]) == result["task_count"]
        assert result["daily"][0]["tasks"] == 0
        assert result["daily"][2]["tasks"] == 2
        assert result["effective_lineages"] == 3 and result["low_sample_warning"]
        assert result["unqueried_ratio"] == 0.5 and result["task_count"] == 4
        assert result["excluded_mismatches"] == 1 and result["mismatch_alert"]
        assert result["mismatch_count"] == 1
        assert [e["release_id"] for e in result["kb_confounding_events"]] == ["B2"]
        assert client.get(API + "/B2", headers={"x-bwd-user": "alpha"}).status_code == 404
        with Session(engine) as db, db.begin():
            release(db, "R2", DEFAULT_SKILL, 6, "K2")
        truncated = checked(client.get(url))
        assert truncated["net_exposure_days"] == len(truncated["daily"]) == 6


@pytest.mark.parametrize(
    "state",
    [
        "kb_switched",
        "PENDING_MANUAL_CONFIRM",
        "completed",
        "rolled_back_auto",
        "rolled_back_manual",
        "same-skill",
    ],
)
def test_committed_switch_timeline(engine, monkeypatch, state):
    monkeypatch.setenv("BWD_DATABASE_URL", engine.url.render_as_string(hide_password=False))
    setup_window(engine)
    switch = MONDAY + timedelta(days=2)
    decision = MONDAY + timedelta(days=4)
    compensated = state.startswith("rolled_back")
    completed = state in ("completed", "same-skill")
    same = state == "same-skill"
    with Session(engine) as db, db.begin():
        receipt = dict(previous="K1", target="K2", switched_at=switch.isoformat())
        if compensated:
            receipt["compensated_to"] = "K1"
        db.add(
            Release(
                release_id="B2",
                skill_id=DEFAULT_SKILL if same else "B",
                created_by="reviewer",
                status="completed" if completed else state,
                activated_at=decision if completed else None,
                completed_at=decision if completed or compensated else None,
                expected_old_snapshot_id="K1",
                target_snapshot_id="K2",
                precondition_receipt_json={"kb_changed": True},
                kb_switch_receipt=receipt,
            )
        )
        db.flush()
        db.add(
            ReleaseAuditEvent(
                release_id="B2",
                event_type="kb_switched",
                created_at=switch + timedelta(microseconds=30),
                detail_json=receipt,
            )
        )
        for key, moment, snapshot in [
            ("before", switch - timedelta(hours=2), "K1"),
            ("early", switch - timedelta(minutes=30), "K2"),
            ("late", switch + timedelta(minutes=30), "K1"),
            ("during", switch + timedelta(hours=3), "K2"),
            ("outside", switch + timedelta(minutes=31), "K1"),
            ("after", decision + timedelta(hours=3), "K1" if compensated else "K2"),
            ("post-decision", decision + timedelta(minutes=20), "K2" if compensated else "K1"),
        ]:
            item = task(db, key)
            item.task_started_at = moment
            item.case_source_type, item.bwd_snapshot_id = "bwd_kb", snapshot
    with TestClient(create_app(), headers=REVIEW) as client:
        url = API + "/R1/live-observation"
        result = checked(client.get(url), "timeline-" + state)
        events = result["kb_confounding_events"]
        expected = [(switch, "K2")]
        if compensated:
            expected.append((decision, "K1"))
        assert [(datetime.fromisoformat(e["activated_at"]), e["snapshot_id"]) for e in events] == (
            expected
        )
        assert all(e["release_id"] == "B2" for e in events)
        assert result["net_exposure_days"] == (4 if same else 14)
        assert result["excluded_mismatches"] == (3 if compensated else 2)
        assert result["mismatch_count"] == (1 if compensated or same else 2)
        assert result["task_count"] == (3 if same else 4 if compensated else 5)
        redacted = checked(client.get(url, headers={"x-bwd-user": "alpha"}), "alpha-" + state)
        if not same:
            assert redacted["kb_confounding_events"] == [e | {"release_id": None} for e in events]


def test_compensation_requires_an_actual_switch(engine, monkeypatch):
    monkeypatch.setenv("BWD_DATABASE_URL", engine.url.render_as_string(hide_password=False))
    setup_window(engine)
    with Session(engine) as db, db.begin():
        db.add(
            Release(
                release_id="aborted",
                skill_id="B",
                created_by="reviewer",
                status="rolled_back_manual",
                completed_at=MONDAY + timedelta(days=1),
                expected_old_snapshot_id="K1",
                target_snapshot_id="K2",
                precondition_receipt_json={"kb_changed": True},
                kb_switch_receipt={"compensated_to": "K1"},
            )
        )
    with TestClient(create_app(), headers=REVIEW) as client:
        url = API + "/R1/live-observation"
        assert checked(client.get(url), "no-switch")["kb_confounding_events"] == []
        with Session(engine) as db, db.begin():
            db.add(
                ReleaseAuditEvent(
                    release_id="aborted",
                    event_type="kb_switched",
                    created_at=MONDAY + timedelta(hours=2),
                )
            )
        events = checked(client.get(url), "audit-switch")["kb_confounding_events"]
        assert [e["snapshot_id"] for e in events] == ["K2", "K1"]
