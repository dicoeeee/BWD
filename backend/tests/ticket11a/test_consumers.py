import json
from datetime import UTC, datetime, timedelta

import pytest
from skill_fixtures import DEFAULT, VERSION, bind_scope, register
from sqlalchemy import text
from sqlalchemy.orm import Session
from workbench_fixtures import MONDAY, task

from bwd.apps.worker import main as worker
from bwd.kernel.enums import EntryScenario, OuterFinalStatus
from bwd.kernel.errors import ConflictError
from bwd.kernel.models import HealingRound, HealingTask, MrBackfillEvent, SyncCursor
from bwd.kernel.settings import Settings


def test_parameterless_worker_partitions_active_skills(http, engine, monkeypatch):
    register(http, "foreign")
    register(http, "retired", status="archived")
    week = datetime.now(UTC) - timedelta(weeks=1)
    days = (week.date() - timedelta(days=week.weekday()) - MONDAY.date()).days
    with Session(engine) as db, db.begin():
        for key in ("one", "two", "foreign-1", "foreign-2", "retired"):
            row = task(db, key, days=days)
            row.skill_id = (
                "foreign"
                if key.startswith("foreign")
                else ("retired" if key == "retired" else DEFAULT)
            )
    monkeypatch.setattr(worker, "settings", Settings())
    worker.app.tasks["workbench.run_weekly_pipeline"].apply(args=(), throw=True)
    week_key = week.strftime("%G-W%V")
    response = http.get("/api/v1/workbench/overview/weekly", params={"week_key": week_key})
    assert response.json()["task_count"] == 2
    with engine.connect() as db:
        cards = (
            db.execute(text("SELECT healing_task_id FROM attribution_cards ORDER BY 1"))
            .scalars()
            .all()
        )
        patterns = db.execute(text("SELECT count(*) FROM problem_patterns")).scalar_one()
        proposals = db.execute(text("SELECT count(*) FROM improvement_proposals")).scalar_one()
    assert (cards, patterns, proposals) == (["foreign-1", "foreign-2", "one", "two"], 0, 0)
    for skill, expected in [("foreign", 2), ("retired", 1)]:
        response = http.get("/api/v1/workbench/overview/weekly", params={"skill_id": skill})
        assert response.json()["task_count"] == expected
    assert (
        http.post(
            "/api/v1/workbench/pipeline/run?skill_id=foreign", json={"week_key": week_key}
        ).json()["task_count"]
        == 2
    )


@pytest.mark.parametrize("explicit", ["unknown", None])
def test_missing_route_rolls_back_page_cursor(ba, collector, engine, explicit):
    bundle = ba.get_task_bundle("demo-alpha")
    ba.publish(
        bundle.model_copy(
            update={
                "skill_id": explicit,
                "task": bundle.task.model_copy(
                    update={
                        "entry_scenario": EntryScenario.VERSION_PIPELINE,
                        "ba_updated_at": bundle.task.ba_updated_at + timedelta(seconds=1),
                    }
                ),
            }
        )
    )
    with pytest.raises(ConflictError):
        collector.sync_ba()
    with Session(engine) as db:
        assert db.get(SyncCursor, "collector.sync_ba") is None
        assert db.get(HealingTask, "demo-alpha") is None


def test_version_task_uses_primary_repo_and_pins_route(
    ba, collector, engine, http, storage, monkeypatch
):
    original = ba.get_task_bundle("demo-alpha")
    primary = "primary"
    secondary = original.task.repo_baselines[0]
    refs = [dict(repo_id=repo, path="pom.xml") for repo in (secondary.repo_id, primary)]
    manifest = json.dumps({"modified_files": refs}).encode()
    fetch = ba.fetch_artifact_bytes
    monkeypatch.setattr(
        ba,
        "fetch_artifact_bytes",
        lambda ref: manifest if ref.endswith("/manifest.json") else fetch(ref),
    )
    register(http, "version", (VERSION,))
    binding = bind_scope(
        http,
        "version",
        VERSION,
        "repo",
        product_id=original.task.product_id,
        project_id=original.task.project_id,
        repo_id=primary,
    )
    b = original.task.model_copy(
        update={
            "ba_updated_at": original.task.ba_updated_at + timedelta(seconds=1),
            "repo_id": primary,
            "repo_baselines": (secondary, secondary.model_copy(update={"repo_id": primary})),
            "mr_iid": None,
            "mr_ref": None,
            "entry_scenario": EntryScenario.VERSION_PIPELINE,
        }
    )
    rounds = (
        original.rounds[0],
        original.rounds[1].model_copy(update={"outer_verify_run_id": "version-build-2"}),
    )
    ba.publish(original.model_copy(update={"task": b, "rounds": rounds}))
    collector.sync_ba()
    with Session(engine) as db:
        row = db.get_one(HealingTask, "demo-alpha")
        assert [r["repo_id"] for r in row.repo_baselines] == [secondary.repo_id, primary]
        first = db.get_one(HealingRound, ("demo-alpha", 1))
        assert (
            json.loads(storage.get_bytes(first.artifacts_uris["manifest"]))["modified_files"]
            == refs
        )
        assert set(row.signal_tags) >= {"MULTI_ROUND_SUCCESS", "TIMEOUT_SUCCESS", "MANIFEST_ERROR"}
        assert db.get(MrBackfillEvent, row.healing_task_id) is None
        first_pin = row.binding_snapshot_ref
        assert (row.skill_id, row.skill_resolution_source) == ("version", "binding_resolved")
        assert row.binding_snapshot_ref and "LOCAL_PASS_OUTER_FAIL@round1" in row.signal_tags
    url = "/api/v1/skills/version/bindings/" + binding["binding_id"]
    assert http.patch(url, json={"status": "inactive"}).status_code == 200
    later = b.model_copy(
        update={
            "ba_updated_at": b.ba_updated_at + timedelta(days=2),
            "outer_final_status": OuterFinalStatus.NO_RECEIPT,
        }
    )
    ba.publish(
        original.model_copy(
            update={
                "skill_id": DEFAULT,
                "task": later,
                "rounds": tuple(
                    r.model_copy(update={"outer_verify_run_id": None, "outer_verify_status": None})
                    for r in original.rounds
                ),
            }
        )
    )
    collector.sync_ba()
    collector.sync_mr_backfill()
    with Session(engine) as db:
        row = db.get_one(HealingTask, "demo-alpha")
        assert row.skill_id == "version" and row.skill_resolution_source == "binding_resolved"
        assert row.binding_snapshot_ref == first_pin
        assert json.loads(storage.get_bytes(first_pin)) == binding
        assert not set(row.signal_tags).intersection(
            {"LOCAL_PASS_OUTER_FAIL@round1", "MULTI_ROUND_SUCCESS", "TIMEOUT_SUCCESS"}
        )
        assert (
            db.get(MrBackfillEvent, row.healing_task_id) is None
            and row.post_adoption_label == "N/A"
        )


def test_late_first_ingest_prefers_explicit_skill_and_audit_filter(http, engine, ba, collector):
    register(http, "explicit", (VERSION,))
    original = ba.get_task_bundle("demo-alpha")
    late = original.task.model_copy(
        update={
            "entry_scenario": EntryScenario.VERSION_PIPELINE,
            "ba_updated_at": original.task.ba_updated_at + timedelta(days=7),
            "mr_iid": None,
        }
    )
    ba.publish(original.model_copy(update={"task": late, "skill_id": "explicit"}))
    collector.sync_ba()
    with Session(engine) as db:
        row = db.get_one(HealingTask, "demo-alpha")
        assert (row.skill_id, row.skill_resolution_source, row.binding_snapshot_ref) == (
            "explicit",
            "ba_explicit",
            None,
        )
    response = http.get(
        "/api/v1/audit/tasks", params={"skill_id": "explicit", "entry_scenario": VERSION}
    )
    assert response.status_code == 200 and response.json()["total"] == 1
    assert response.json()["items"][0]["skill_id"] == "explicit"
