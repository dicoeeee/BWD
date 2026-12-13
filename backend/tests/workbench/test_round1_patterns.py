import pytest
from rework11_fixtures import reviewer, s8_repos, snapshot
from s8_fixtures import GENERIC, NOTE, WB, checked, manual, patch, review, verify
from sqlalchemy.orm import Session
from workbench_fixtures import MONDAY, WEEK, card, pattern, task

from bwd.apps import bootstrap
from bwd.domains.workbench.facade import mark_released
from bwd.kernel.models import ProblemPattern, Release
from bwd.kernel.settings import Settings

__all__ = ["s8_repos", "reviewer"]


@pytest.fixture
def source_pattern(demo_targets):
    engine, _, _ = demo_targets
    with Session(engine) as db, db.begin():
        pattern(db, "source")
        for n in range(6):
            task(db, f"task{n}", days=7 if n >= 3 else 0)
    bootstrap.build_workbench(Settings(), engine=engine).run_week("2026-W49")
    with Session(engine) as db, db.begin():
        for n in range(6):
            card(db, f"task{n}").pattern_id = "source"
    return "source"


def test_repaired_blocked_proposal_can_be_registered_for_release(
    reviewer, s8_repos, engine, source_pattern
):
    p = checked(
        manual(
            reviewer,
            s8_repos,
            NOTE,
            repo=GENERIC,
            change=lambda _: "MR-only\n",
            pattern_id=source_pattern,
        )
    )
    assert p["status"] == "s8a_blocked"
    old = (s8_repos.root / GENERIC / NOTE).read_text()
    edited = review(reviewer, p, action="edit", git_diff_text=patch(NOTE, old, old + "\n"))
    p = checked(edited)
    assert p["status"] == "pending_review"
    checked(review(reviewer, p))
    result = verify(reviewer, p)
    r = checked(result)
    with Session(engine) as db, db.begin():
        db.add(
            Release(
                skill_id="ci-self-healing",
                release_id="released",
                release_kind="standard",
                status="completed",
                target_snapshot_id=r["candidate_snapshot_id"],
                created_by="reviewer",
                proposal_ids=[p["proposal_id"]],
                activated_at=MONDAY,
            )
        )
    mark_released("released", [p["proposal_id"]], MONDAY, engine=engine)
    with Session(engine) as db:
        assert db.get_one(ProblemPattern, source_pattern).status == "released_observing"
    snapshot("pattern-release", edited, result, pattern_status="released_observing")


@pytest.mark.parametrize("status", ["released_observing", "resolved"])
def test_manual_and_weekly_respect_observation(reviewer, s8_repos, engine, source_pattern, status):
    with Session(engine) as db, db.begin():
        db.get_one(ProblemPattern, source_pattern).status = status
    point = manual(reviewer, s8_repos, pattern_id=source_pattern)
    run = reviewer.post(WB + "/pipeline/run", json={"week_key": WEEK})
    checked(run)
    rows = checked(reviewer.get(WB + "/proposals"))
    assert point.status_code == 409 and not rows
    with Session(engine) as db:
        assert db.get_one(ProblemPattern, source_pattern).status == status
    snapshot("pattern-" + status, point, pattern_status=status, proposal_count=len(rows))


def test_merged_pattern_family_dedupes_in_flight_source_across_weeks(
    reviewer, s8_repos, engine, source_pattern
):
    p = checked(manual(reviewer, s8_repos, pattern_id=source_pattern, week_key=WEEK))
    with Session(engine) as db, db.begin():
        pattern(db, "middle")
        pattern(db, "target")
    for a, b in [("source", "middle"), ("middle", "target")]:
        checked(
            reviewer.post(
                WB + "/patterns/merge", json={"source_pattern_id": a, "target_pattern_id": b}
            )
        )
    point = manual(reviewer, s8_repos, pattern_id="target", week_key="2026-W49")
    checked(reviewer.post(WB + "/pipeline/run", json={"week_key": "2026-W49"}))
    listed = reviewer.get(WB + "/proposals")
    assert point.status_code == 409 and [r["proposal_id"] for r in checked(listed)] == [
        p["proposal_id"]
    ]
    snapshot("pattern-family", point, listed)


def test_merge_after_verification_keeps_release_registration(
    reviewer, s8_repos, engine, source_pattern
):
    p = checked(manual(reviewer, s8_repos, pattern_id=source_pattern))
    checked(review(reviewer, p))
    result = checked(verify(reviewer, p))
    with Session(engine) as db, db.begin():
        pattern(db, "release-target")
        db.add(
            Release(
                skill_id="ci-self-healing",
                release_id="merged",
                release_kind="standard",
                status="completed",
                target_snapshot_id=result["candidate_snapshot_id"],
                created_by="reviewer",
                proposal_ids=[p["proposal_id"]],
                activated_at=MONDAY,
            )
        )
    checked(
        reviewer.post(
            WB + "/patterns/merge",
            json={"source_pattern_id": source_pattern, "target_pattern_id": "release-target"},
        )
    )
    mark_released("merged", [p["proposal_id"]], MONDAY, engine=engine)
    with Session(engine) as db:
        assert db.get_one(ProblemPattern, "release-target").status == "released_observing"
