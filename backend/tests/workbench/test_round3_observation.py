"""Follow an actual S8b candidate's release receipt across soft merges and weekly runs."""

from datetime import datetime, timedelta

import pytest
from rework11_fixtures import reviewer, s8_repos, snapshot
from s8_fixtures import WB, checked, manual, review, verify
from sqlalchemy.orm import Session
from workbench_fixtures import MONDAY, WEEK, card, pattern, task

from bwd.domains.workbench.facade import mark_released, revert_released
from bwd.kernel.models import ImprovementProposal, ProblemPattern, Release

__all__ = ["s8_repos", "reviewer"]


@pytest.fixture
def family(engine, board):
    with Session(engine) as db, db.begin():
        for key in ("source", "middle", "target"):
            pattern(db, key, fp=key)
            task(db, "history-" + key, fp=key, days=-2)
        for n in range(3):
            task(db, f"older-{n}", fp="source", days=-3)
        for day in (0, 7):
            task(db, f"recurring-{day}", fp="source", days=day)
            for n in range(3):
                task(db, f"unrelated-{day}-{n}", fp="other", days=day)
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        for key in ("source", "middle", "target"):
            card(db, "history-" + key).pattern_id = key


def release(http, repos, engine, owner, activated):
    p = checked(manual(http, repos, pattern_id=owner))
    checked(review(http, p))
    candidate = verify(http, p)
    data = checked(candidate)
    rid = "release-" + owner
    ids = [p["proposal_id"]]
    with Session(engine) as db, db.begin():
        db.add(
            Release(
                skill_id="ci-self-healing",
                release_id=rid,
                release_kind="standard",
                status="completed",
                target_snapshot_id=data["candidate_snapshot_id"],
                created_by="reviewer",
                proposal_ids=ids,
                activated_at=activated,
            )
        )
    mark_released(rid, ids, activated, engine=engine)
    return candidate, rid, ids


def merge(http, src, dst):
    return http.post(
        WB + "/patterns/merge", json={"source_pattern_id": src, "target_pattern_id": dst}
    )


def binding(row):
    start = row["observation_started_at"]
    return row["status"], row["linked_release_id"], datetime.fromisoformat(start) if start else None


def state(http, key):
    return next(p for p in checked(http.get(WB + "/patterns")) if p["pattern_id"] == key)


@pytest.mark.parametrize("at_merge", ["released_observing", "resolved"])
def test_merge_carries_receipt_through_observation_replay_and_rollback(
    family, reviewer, s8_repos, engine, board, at_merge
):
    candidate, rid, ids = release(reviewer, s8_repos, engine, "source", MONDAY)
    if at_merge == "resolved":
        board.run_week("2026-W49")
    assert binding(state(reviewer, "source")) == (at_merge, rid, MONDAY)
    first = merge(reviewer, "source", "middle")
    second = merge(reviewer, "middle", "target")
    assert binding(checked(first)) == binding(checked(second)) == (at_merge, rid, MONDAY)

    mark_released(rid, ids, MONDAY, engine=engine)
    assert binding(checked(merge(reviewer, "source", "target"))) == (at_merge, rid, MONDAY)
    duplicate = manual(reviewer, s8_repos, pattern_id="target", week_key="2026-W49")
    assert duplicate.status_code == 409 and "observation" in duplicate.json()["message"]
    # W48 ends after one week, W49 after two full weeks of exposure.
    week = WEEK if at_merge == "released_observing" else "2026-W49"
    run = reviewer.post(WB + "/pipeline/run", json={"week_key": week})
    checked(run)
    with Session(engine) as db:
        member = card(db, "recurring-0" if week == WEEK else "recurring-7")
        assert member.pattern_id in {"source", "middle", "target"}
    proposals = reviewer.get(WB + "/proposals")
    assert [
        p["proposal_id"]
        for p in checked(proposals)
        if p["pattern_id"] in {"source", "middle", "target"}
    ] == ids
    assert binding(state(reviewer, "target")) == (at_merge, rid, MONDAY)
    board.run_week("2026-W49")
    mark_released(rid, ids, MONDAY, engine=engine)
    observed = reviewer.get(WB + "/patterns")
    assert binding(next(p for p in checked(observed) if p["pattern_id"] == "target")) == (
        "resolved",
        rid,
        MONDAY,
    )

    for _ in range(2):
        revert_released(rid, ids, "approved", engine=engine)
    after = reviewer.get(WB + "/patterns")
    assert binding(next(p for p in checked(after) if p["pattern_id"] == "target")) == (
        "proposed",
        None,
        None,
    )
    with Session(engine) as db:
        assert db.get_one(ImprovementProposal, ids[0]).status == "approved"
        for key in ("source", "middle", "target"):
            assert db.get_one(ProblemPattern, key).linked_release_id is None
    snapshot(
        "merged-" + at_merge, candidate, first, second, duplicate, run, proposals, observed, after
    )


@pytest.mark.parametrize(
    "newest,rollback_older", [("source", True), ("target", True), ("target", False)]
)
def test_later_observation_owns_survivor_across_stale_callback_and_rollback(
    family, reviewer, s8_repos, engine, newest, rollback_older
):
    other = "target" if newest == "source" else "source"
    first = MONDAY - timedelta(days=1)
    _, old_rid, old_ids = release(reviewer, s8_repos, engine, other, first)
    _, new_rid, new_ids = release(reviewer, s8_repos, engine, newest, MONDAY)
    merged = merge(reviewer, "source", "target")
    expected = ("released_observing", new_rid, MONDAY)
    assert binding(checked(merged)) == expected
    mark_released(old_rid, old_ids, first, engine=engine)
    if rollback_older:
        revert_released(old_rid, old_ids, "approved", engine=engine)
    assert binding(state(reviewer, "target")) == expected
    mark_released(new_rid, new_ids, MONDAY, engine=engine)
    revert_released(new_rid, new_ids, "approved", engine=engine)
    assert binding(state(reviewer, "target")) == ("proposed", None, None)
    assert binding(checked(merge(reviewer, "source", "target"))) == ("proposed", None, None)
