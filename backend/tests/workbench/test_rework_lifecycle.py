from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, event
from sqlalchemy.orm import Session
from workbench_fixtures import API, MONDAY, WEEK, pattern, task

from bwd.apps.api.main import create_app
from bwd.domains.workbench import facade
from bwd.kernel.models import ImprovementProposal, KbSnapshot, ProblemPattern, Release
from bwd.kernel.settings import Settings


@pytest.mark.parametrize("intermediate", [False, True])
def test_observation_catches_a_rebound_that_subsides_before_the_last_week(
    board, engine, intermediate
):
    with Session(engine) as db, db.begin():
        p = pattern(db, "observed", status="released_observing")
        p.linked_release_id, p.observation_started_at = "R", MONDAY
        for day, fp in [
            (-5, "compiler incompatible"),
            (0, "different"),
            (7, "different"),
            (14, "compiler incompatible"),
            (21, "different"),
        ]:
            task(db, f"observation-{day}", fp=fp, days=day)
    board.run_week("2026-W49")
    with Session(engine) as db:
        assert db.get_one(ProblemPattern, "observed").status == "resolved"
    if intermediate:
        board.run_week("2026-W50")
    board.run_week("2026-W51")
    with Session(engine) as db:
        assert db.get_one(ProblemPattern, "observed").status == "regressed"


def test_rollback_restores_receipt_proposals_independently_of_current_pattern_owner(engine):
    with Session(engine) as db, db.begin():
        pattern(db, "P", status="proposed")
        db.add(
            KbSnapshot(
                snapshot_id="S",
                repo_commits_digest="d",
                repo_commits={},
                shared_commit_sha="a" * 40,
                snapshot_type="released",
                build_status="ready",
            )
        )
        db.flush()
        for key, pid in [("alone", None), ("old", "P"), ("new", "P"), ("reissued", None)]:
            db.add(
                ImprovementProposal(
                    proposal_id=key,
                    week_key="2026-W49" if key == "new" else WEEK,
                    pattern_id=pid,
                    title=key,
                    improvement_layer="generic_skill",
                    risk_level="low",
                    status="s8b_verified",
                    git_diff_text="diff",
                )
            )
        for n, ids in [(1, ["alone", "old", "reissued"]), (2, ["new", "reissued"])]:
            db.add(
                Release(
                    skill_id="ci-self-healing",
                    release_id=f"R{n}",
                    release_kind="standard",
                    status="completed",
                    target_snapshot_id="S",
                    created_by="reviewer",
                    proposal_ids=ids,
                    activated_at=MONDAY + timedelta(days=n),
                )
            )
    facade.mark_released(
        "R1", ["alone", "old", "reissued"], MONDAY + timedelta(days=1), engine=engine
    )
    facade.mark_released("R2", ["new", "reissued"], MONDAY + timedelta(days=2), engine=engine)
    for _ in range(2):
        facade.revert_released("R1", ["alone", "old", "reissued"], "approved", engine=engine)
        with Session(engine) as db:
            assert {
                k: db.get_one(ImprovementProposal, k).status
                for k in ("alone", "old", "new", "reissued")
            } == {"alone": "approved", "old": "approved", "new": "released", "reissued": "released"}
            p = db.get_one(ProblemPattern, "P")
            assert (p.status, p.linked_release_id, p.observation_started_at) == (
                "released_observing",
                "R2",
                MONDAY + timedelta(days=2),
            )
    with Session(engine) as db, db.begin():
        db.get_one(ImprovementProposal, "old").status = "pending_review"
    facade.revert_released("R1", ["old"], "approved", engine=engine)
    with Session(engine) as db:
        assert db.get_one(ImprovementProposal, "old").status == "pending_review"


def test_zero_baseline_share_keeps_pattern_observing_when_skipping_weeks(board, engine):
    with Session(engine) as db, db.begin():
        p = pattern(db, "zero", status="released_observing")
        p.linked_release_id, p.observation_started_at = "R", MONDAY
        task(db, "baseline-other", fp="different", days=-2)
        task(db, "after", days=1)
        task(db, "later", days=19)
    board.run_week("2026-W47")
    board.run_week("2026-W51")
    with Session(engine) as db:
        assert db.get_one(ProblemPattern, "zero").status == "released_observing"


def test_workbench_router_disposes_the_engine_used_for_requests_on_lifespan_exit(engine):
    pools = {}

    def record(conn, cursor, statement, parameters, context, executemany):
        if "FROM problem_patterns" in statement:
            pools[conn.engine] = conn.engine.pool

    settings = Settings(database_url=SecretStr(engine.url.render_as_string(hide_password=False)))
    event.listen(Engine, "before_cursor_execute", record)
    try:
        with TestClient(create_app(settings), headers={"x-bwd-user": "reviewer"}) as http:
            assert http.get(API + "/patterns").status_code == 200
            assert len(pools) == 1
            assert all(used.pool is pool for used, pool in pools.items())
        # Repeatable-read OptionEngine shares its physical pool with the router-owned engine.
        assert all(used.pool is not pool and pool.checkedin() == 0 for used, pool in pools.items())
    finally:
        event.remove(Engine, "before_cursor_execute", record)
        for used, pool in pools.items():
            if used.pool is pool:
                used.dispose()
