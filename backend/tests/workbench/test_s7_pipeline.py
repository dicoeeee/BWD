from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient
from s8_fixtures import SKILL, WB, checked, manual, s8_repos
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from workbench_fixtures import WEEK, card, pattern, task

from bwd.adapters.mock.agent_stub import AgentStub
from bwd.apps import bootstrap
from bwd.apps.api.main import create_app
from bwd.apps.worker.main import app
from bwd.domains.workbench.facade import WORKBENCH_LOCK
from bwd.kernel.models import ImprovementProposal
from bwd.kernel.settings import Settings

__all__ = ["s8_repos"]


def members(db):
    p = pattern(db, "PAT-S7")
    p.attribution_type = "knowledge_gap"
    for n, (product, project) in enumerate(
        [("alpha", "core"), ("beta", "web"), ("alpha", "gateway")]
    ):
        task(db, "source" + str(n), product=product, project=project)
    return p


@pytest.mark.parametrize("during_generation", ["keep", "pause", "move"])
def test_reserve_before_agent_cross_week_statuses_and_frozen_evidence(
    s8_repos, demo_targets, monkeypatch, during_generation
):
    engine, _, _ = demo_targets
    with Session(engine) as db, db.begin():
        members(db)
        for key in ("later", "newer", "newest"):
            task(db, key, days=7)
    agent = AgentStub()
    started, proceed = Event(), Event()
    generate = agent.generate_git_diff
    calls = []

    def observed(tree, prompt, allowed_paths, *args):
        assert (tree / ".git").exists()
        calls.append(tuple(allowed_paths))
        started.set()
        assert proceed.wait(25)
        return generate(tree, prompt, allowed_paths, *args)

    monkeypatch.setattr(agent, "generate_git_diff", observed)
    monkeypatch.setattr(bootstrap, "build_agent", lambda _: agent)
    board = bootstrap.build_workbench(Settings(), engine=engine)
    board.run_week("2026-W49")
    with Session(engine) as db, db.begin():
        for key in ("later", "newer", "newest"):
            card(db, key).pattern_id = "PAT-S7"
        for n in range(3):
            source = card(db, "source" + str(n))
            source.pattern_id = "PAT-S7"
            source.improvement_target = source.improvement_target | {
                "location": "SKILL.md#构建排错"
            }
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as http:

        def run(week=WEEK):
            return checked(http.post(WB + "/pipeline/run", json={"week_key": week}))

        with ThreadPoolExecutor(2) as workers:
            first = workers.submit(run)
            assert started.wait(8)
            try:
                with Session(engine) as db:
                    assert (
                        db.scalar(
                            select(func.pg_try_advisory_xact_lock(func.hashtext(WORKBENCH_LOCK)))
                        )
                        is True
                    )
                other = workers.submit(run, "2026-W49")
                assert other.result(timeout=15)["week_key"] == "2026-W49"
                if during_generation == "pause":
                    url = WB + "/discussions/pattern/PAT-S7"
                    scope = {"skill_id": "ci-self-healing", "week_key": WEEK}
                    version = checked(http.get(url, params=scope))["evidence_version"]
                    checked(
                        http.post(
                            url + "/decisions",
                            params=scope,
                            json={
                                "kind": "no_change",
                                "client_id": "pause",
                                "text": "现有证据不足",
                                "expected_version": version,
                            },
                        )
                    )
                elif during_generation == "move":
                    with Session(engine) as db, db.begin():
                        card(db, "source0").pattern_id = None
            finally:
                proceed.set()
            assert first.result()["week_key"] == WEEK
            assert other.result()["week_key"] == "2026-W49"
        assert len(calls) == 1
        if during_generation != "keep":
            assert checked(http.get(WB + "/proposals")) == []
            return
        (p,) = checked(http.get(WB + "/proposals"))
        assert p["pattern_id"] == "PAT-S7" and p["status"] == "NEEDS_SPEC_REVIEW"
        assert p["target_files"] == [SKILL]
        assert len(p["evidence_cards"]) == 3
        with Session(engine) as db, db.begin():
            row = db.get_one(ImprovementProposal, p["proposal_id"])
            assert set(row.recommended_eval_tags["evidence_card_ids"]) == {
                e["card_id"] for e in p["evidence_cards"]
            }
            assert len(checked(http.get(WB + "/proposals"))[0]["evidence_cards"]) == 3
        for status in (
            "draft",
            "s8a_blocked",
            "NEEDS_SPEC_REVIEW",
            "pending_review",
            "approved",
            "s8b_verified",
        ):
            with Session(engine) as db, db.begin():
                db.get_one(ImprovementProposal, p["proposal_id"]).status = status
            checked(http.post(WB + "/pipeline/run", json={"week_key": "2026-W49"}))
            assert len(calls) == 1
        (partial,) = checked(http.get(WB + "/proposals", headers={"x-bwd-user": "alpha"}))
        assert [e["healing_task_id"] for e in partial["evidence_cards"]] == ["source0"]
        assert partial["evidence_cards"][0]["round_numbers"] == [1]
        assert partial["evidence_cards"][0]["evidence_kinds"]
        with Session(engine) as db, db.begin():
            db.get_one(ImprovementProposal, p["proposal_id"]).status = "rejected"
        run()
        assert len(calls) == 1
        retry = checked(manual(http, s8_repos, pattern_id=p["pattern_id"]))
        assert retry["proposal_id"] != p["proposal_id"]
        assert (
            checked(http.get(WB + "/overview/weekly", params={"week_key": WEEK}))["task_count"] == 3
        )


def test_s9_queue_and_weekly_beat(s8_repos, demo_targets, monkeypatch):
    engine, _, _ = demo_targets
    with Session(engine) as db, db.begin():
        for index, layer in enumerate(("generic_skill", "enterprise_output", "case_source_config")):
            p = pattern(db, "PAT-" + str(index), fp="family" + str(index))
            p.improvement_layer = layer
            for n in range(3):
                task(db, f"{index}-{n}", fp="family" + str(index))
    board = bootstrap.build_workbench(Settings(), engine=engine)
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        for index in range(3):
            for n in range(3):
                card(db, f"{index}-{n}").pattern_id = "PAT-" + str(index)
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as http:
        checked(http.post(WB + "/pipeline/run", json={"week_key": WEEK}))
        queue = checked(http.get(WB + "/proposals", params={"week_key": WEEK}))
        assert {p["status"] for p in queue} == {
            "NEEDS_SPEC_REVIEW",
            "pending_review",
            "s8a_blocked",
        }
        assert all(p["week_key"] == WEEK for p in queue)
        assert (
            checked(http.get(WB + "/overview/weekly", params={"week_key": WEEK}))["task_count"] == 9
        )
    job = "workbench.run_weekly_pipeline"
    schedule = next(s["schedule"] for s in app.conf.beat_schedule.values() if s["task"] == job)
    assert schedule.day_of_week == {1} and schedule.hour == {2}
    from bwd.apps.worker import main as worker

    monkeypatch.setattr(worker, "settings", Settings())
    app.tasks[job].run(WEEK)
    with Session(engine) as db:
        assert len(db.scalars(select(ImprovementProposal)).all()) == len(queue)
