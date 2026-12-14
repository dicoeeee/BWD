import hashlib
import json
import time
from collections import Counter

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from s8_fixtures import s8_repos
from skill_fixtures import DEFAULT, MR, SKILLS, definition
from sqlalchemy import select
from sqlalchemy.orm import Session
from workbench_fixtures import WEEK, RecordingAgent, task

from bwd.apps.api.main import create_app
from bwd.domains.workbench._internal import facts
from bwd.domains.workbench.facade import WORKBENCH_LOCK, Workbench
from bwd.kernel.logging import JsonFormatter
from bwd.kernel.models import AttributionCard, HealingTask, Skill
from bwd.kernel.settings import Settings

__all__ = ["s8_repos"]


def test_operational_defaults_and_bounds(monkeypatch):
    cfg = Settings(_env_file=None)
    assert (cfg.weekly_audit_cap, cfg.weekly_audit_cap_mode) == (20, "per_skill")
    assert cfg.workbench_lock_warn_ms == 5000
    for name, bad in [("BWD_WEEKLY_AUDIT_CAP", "0"), ("BWD_WEEKLY_AUDIT_CAP_MODE", "random")]:
        with monkeypatch.context() as env:
            env.setenv(name, bad)
            with pytest.raises(ValidationError):
                Settings()


@pytest.mark.parametrize("mode", ["global", "per_skill"])
@pytest.mark.parametrize("reverse", [True, False])
def test_cap_across_skills_order_independent_and_repeatable(
    engine, storage, monkeypatch, mode, reverse
):
    monkeypatch.setenv("BWD_WEEKLY_AUDIT_CAP", "3")
    monkeypatch.setenv("BWD_WEEKLY_AUDIT_CAP_MODE", mode)
    board = Workbench(engine, RecordingAgent(), storage)
    with Session(engine) as db, db.begin():
        db.add(Skill(**definition("second")))
        db.add(Skill(**definition("archived", status="archived")))
        db.flush()
        for skill in (DEFAULT, "second", "archived"):
            for i in range(5):
                row = task(db, f"{skill}-{i}", tags=["MANIFEST_ERROR"] if i == 4 else [])
                row.skill_id = skill
    order = sorted(board.active_skills(), reverse=reverse)

    def samples():
        with Session(engine) as db:
            return dict(
                db.execute(
                    select(HealingTask.healing_task_id, HealingTask.skill_id)
                    .join(AttributionCard)
                    .where(AttributionCard.sampled_for_audit_week == WEEK)
                ).all()
            )

    for skill in order:
        board.run_week(WEEK, skill)
    selected = samples()
    expected = {DEFAULT: 2, "second": 1} if mode == "global" else {DEFAULT: 3, "second": 3}
    assert Counter(selected.values()) == expected
    assert {DEFAULT + "-4", "second-4"} <= selected.keys()
    for skill in reversed(order):
        board.run_week(WEEK, skill)
    assert samples() == selected


def test_reserved_skill_and_binding_and_legacy_reads(demo_targets, s8_repos, engine):
    with Session(engine) as db, db.begin():
        db.add(Skill(**definition("all")))
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as client:
        body = {
            "binding_id": "one",
            "entry_scenario": MR,
            "scope_level": "product",
            "product_id": "alpha",
        }
        results = [
            client.post(SKILLS, json=definition("all", platform_a_name="new")),
            client.post(f"{SKILLS}/all/bindings", json=body),
            client.post(f"{SKILLS}/{DEFAULT}/bindings", json=body | {"binding_id": "all"}),
        ]
        assert [r.status_code for r in results] == [422, 422, 422]
        assert "all" in {s["skill_id"] for s in client.get(SKILLS).json()}
        assert client.get(f"{SKILLS}/all").json()["skill_id"] == "all"
        assert client.get(f"{SKILLS}/all/bindings").json() == []


@pytest.mark.parametrize("rollback", [True, False])
def test_slow_lock_timing_survives_flush_and_rollback(engine, caplog, monkeypatch, rollback):
    monkeypatch.setenv("BWD_WORKBENCH_LOCK_WARN_MS", "1")
    with Session(engine) as db:
        execute = db.execute

        def delayed(*args, **kwargs):
            time.sleep(0.005)
            return execute(*args, **kwargs)

        monkeypatch.setattr(db, "execute", delayed)
        facts.write_lock(db)
        db.add(Skill(**definition("temporary")))
        db.flush()
        facts.write_lock(db)
        time.sleep(0.01)
        db.rollback() if rollback else db.commit()
    records = [
        json.loads(JsonFormatter().format(r))
        for r in caplog.records
        if r.levelname == "WARNING" and getattr(r, "lock_name", None) == WORKBENCH_LOCK
    ]
    assert len(records) == 1
    assert records[0]["wait_ms"] >= 4
    assert records[0]["hold_ms"] >= 9
    assert records[0]["threshold_ms"] == 1


def test_global_replay_preserves_graded_slots_and_separates_weeks(engine, storage, monkeypatch):
    monkeypatch.setenv("BWD_WEEKLY_AUDIT_CAP", "2")
    monkeypatch.setenv("BWD_WEEKLY_AUDIT_CAP_MODE", "global")
    board = Workbench(engine, RecordingAgent(), storage)
    with Session(engine) as db, db.begin():
        db.add(Skill(**definition("second")))
        db.flush()
        task(db, "first")
        board.replay_tasks(db, ["first"])
        graded = db.scalars(select(AttributionCard)).one()
        graded.human_audit_accurate = False
        graded.human_audit_note = "keep this decision"
        for name, days in (("second", 0), ("low", 0), ("next", 7)):
            row = task(db, name, days=days, tags=["MANIFEST_ERROR"] if name == "second" else [])
            row.skill_id = "second"
        board.replay_tasks(db, ["second", "low", "next"])
    with Session(engine) as db:
        rows = {c.healing_task_id: c for c in db.scalars(select(AttributionCard))}
        assert rows["first"].human_audit_note == "keep this decision"
        assert rows["first"].human_audit_accurate is False
        assert rows["first"].sampled_for_audit_week == rows["second"].sampled_for_audit_week == WEEK
        assert rows["low"].sampled_for_audit_week is None
        assert rows["next"].sampled_for_audit_week == "2026-W49"


def per_skill(engine, storage, cap):
    settings = Settings(weekly_audit_cap_mode="per_skill", weekly_audit_cap=cap)
    return Workbench(engine, RecordingAgent(), storage, settings=settings)


def queue(engine, week=WEEK):
    with Session(engine) as db:
        return {
            c.healing_task_id: (c.card_id, c.human_audit_accurate, c.human_audit_note)
            for c in db.scalars(
                select(AttributionCard).where(AttributionCard.sampled_for_audit_week == week)
            )
        }


@pytest.mark.parametrize("partial", [False, True], ids=["weekly", "partial_replay"])
@pytest.mark.parametrize("cap", [4, 2, 1], ids=["trim", "fully_graded", "over_graded"])
def test_rework1_lower_per_skill_cap_preserves_grades_and_priority(engine, storage, cap, partial):
    ordinary = ["one", "two", "three"]
    with Session(engine) as db, db.begin():
        for key in [*ordinary, "right", "wrong", "risk"]:
            task(db, key, tags=["MANIFEST_ERROR"] if key == "risk" else [])
        task(db, "next-week", days=7)
    initial = per_skill(engine, storage, 6)
    initial.run_week(WEEK)
    initial.run_week("2026-W49")
    with Session(engine) as db, db.begin():
        for c in db.scalars(select(AttributionCard)):
            if c.healing_task_id in ("right", "wrong"):
                c.human_audit_accurate = c.healing_task_id == "right"
                c.human_audit_note = "keep " + c.healing_task_id
    before = queue(engine)
    assert len(before) == 6
    next_week = queue(engine, "2026-W49")
    assert set(next_week) == {"next-week"}
    reduced = per_skill(engine, storage, cap)
    if partial:
        with Session(engine) as db, db.begin():
            reduced.replay_tasks(db, ["one"])
    else:
        reduced.run_week(WEEK)
    first = min(ordinary, key=lambda k: hashlib.sha256(f"{WEEK}:{k}".encode()).digest())
    keep = {"right", "wrong"} | ({"risk", first} if cap == 4 else set())
    expected = {k: before[k] for k in keep}
    assert queue(engine) == expected
    assert queue(engine, "2026-W49") == next_week
    with Session(engine) as db, db.begin():
        task(db, "late-risk", tags=["MANIFEST_ERROR"])
    reduced.run_week(WEEK)
    assert queue(engine) == expected


def test_rework1_per_skill_queue_stable_and_archived_slots_untouched(engine, storage):
    with Session(engine) as db, db.begin():
        db.add(Skill(**definition("history")))
        db.flush()
        for key in ("a", "b", "c"):
            task(db, key)
            task(db, "old-" + key).skill_id = "history"
    initial = per_skill(engine, storage, 3)
    initial.run_week(WEEK)
    initial.run_week(WEEK, "history")
    before = queue(engine)
    assert len(before) == 6
    with Session(engine) as db, db.begin():
        db.get_one(Skill, "history").status = "archived"
        task(db, "new-risk", tags=["MANIFEST_ERROR"])
    initial.run_week(WEEK)
    assert queue(engine) == before
    reduced = per_skill(engine, storage, 1)
    with Session(engine) as db, db.begin():
        reduced.replay_tasks(db, ["old-a", "a"])
    result = queue(engine)
    assert len(result) == 4
    for key in ("old-a", "old-b", "old-c"):
        assert result[key] == before[key]
