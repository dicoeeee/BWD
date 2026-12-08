import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from workbench_fixtures import API, WEEK, card, pattern, task

from bwd.adapters.mock.agent_stub import AgentStub
from bwd.domains.workbench.facade import Workbench
from bwd.kernel.models import AttributionCard, HealingRound, ProblemPattern


@pytest.mark.parametrize("order", ["late-first", "chronological", "concurrent"])
def test_adjacent_weeks_converge_on_membership_count_and_active_top(board, engine, http, order):
    late = "2026-W49"
    with Session(engine) as db, db.begin():
        for key, day in [("old1", -21), ("old2", -20), ("current", 1), ("later", 8)]:
            task(db, key, days=day)
        task(db, "unrelated", fp="other", days=8)
    if order == "concurrent":
        gate = Barrier(2)

        def run(week):
            gate.wait(timeout=10)
            board.run_week(week)

        with ThreadPoolExecutor(2) as pool:
            list(pool.map(run, [late, WEEK]))
    else:
        for week in (late, WEEK) if order == "late-first" else (WEEK, late):
            board.run_week(week)
    with Session(engine) as db:
        row = db.scalars(select(ProblemPattern)).one()
        assert {card(db, k).pattern_id for k in ("old1", "old2", "current", "later")} == {
            row.pattern_id
        }
        assert card(db, "unrelated").pattern_id is None
        assert row.occurrences_4w == 2
        owner, score = row.pattern_id, row.priority_score
    top = http.get(API + "/overview/weekly", params={"week_key": late}).json()["top_patterns"]
    assert [(p["pattern_id"], p["occurrences_4w"], p["priority_score"]) for p in top] == [
        (owner, 2, score)
    ]


def test_handoff_tag_and_audited_valid_handoff_stay_visible_but_outside_patterns(
    board, engine, http, agent, monkeypatch
):
    original = agent.run_structured_task

    def classify(kind, prompt, *args, **kwargs):
        result = original(kind, prompt, *args, **kwargs)
        if (
            kind == "attribution"
            and json.loads(prompt)["task"]["error_fingerprint"] == "legitimate"
        ):
            result["disposition_verdict"] = "valid_handoff"
        return result

    monkeypatch.setattr(agent, "run_structured_task", classify)
    with Session(engine) as db, db.begin():
        for i in range(3):
            task(db, f"policy-{i}", final="skip", tags=["POLICY_EXPECTED_HANDOFF"])
            task(db, f"valid-{i}", fp="legitimate", final="skip", tags=["STD_FLOW_TO_ADVISED"])
    board.run_week(WEEK)
    weekly = http.get(API + "/overview/weekly").json()
    assert weekly["task_count"] == 6 and sum(r["count"] for r in weekly["signal_distribution"]) == 6
    assert len(http.get(API + "/audit-sample").json()["items"]) == 6
    assert weekly["top_patterns"] == []
    with Session(engine) as db:
        assert not db.scalars(select(ProblemPattern)).all()


@pytest.mark.parametrize("weeks", [(WEEK, "2026-W49"), ("2026-W49", WEEK)])
@pytest.mark.parametrize("existing", [False, True], ids=["new-pattern", "existing-pattern"])
def test_earlier_discovery_keeps_persistent_state_when_later_week_is_inactive(
    board, engine, http, weeks, existing
):
    with Session(engine) as db, db.begin():
        if existing:
            pattern(db, "catalog", status="emerging")
        for key, day in [("first", -21), ("second", -20), ("third", 1)]:
            task(db, key, days=day)
        task(db, "other", fp="unrelated", days=8)
    for week in weeks:
        board.run_week(week)
    with Session(engine) as db:
        row = db.scalars(select(ProblemPattern)).one()
        assert (row.status, row.occurrences_4w) == ("persistent", 1)
        if existing:
            assert row.pattern_id == "catalog"
    top = http.get(API + "/overview/weekly", params={"week_key": "2026-W49"}).json()
    assert top["top_patterns"] == []


def clean(db, key, duration, tokens, *, days=0):
    task(
        db, key, days=days, tags=["SINGLE_ROUND_CLEAN_PASS"], final="success", first_outer="success"
    )
    row = db.get_one(HealingRound, (key, 1))
    row.duration_sec = duration
    row.token_usage = {"input_tokens": 50, "output_tokens": 20, "cache_read_tokens": tokens}


def test_clean_pass_efficiency_uses_both_cost_dimensions_and_weekly_control_population(
    engine, storage, http
):
    board = Workbench(engine, AgentStub(), storage)
    with Session(engine) as db, db.begin():
        for i in range(30):
            clean(db, f"clean-{i:02}", {0: 800, 1: 700}.get(i, 10), 9000 if i == 2 else 1)
        for i in range(10):
            clean(db, f"older-{i:02}", 5000, 20000, days=-7)
    board.run_week(WEEK)

    def members(db):
        return set(
            db.scalars(
                select(AttributionCard.healing_task_id).where(
                    AttributionCard.pattern_id.is_not(None)
                )
            )
        )

    with Session(engine) as db:
        assert members(db) == {"clean-00", "clean-01", "clean-02"}
        p = db.scalars(select(ProblemPattern)).one()
        assert (p.attribution_type, p.occurrences_4w) == ("cost_redundancy", 3)
        assert all(card(db, k).disposition_verdict == "efficiency_issue" for k in members(db))
        assert card(db, "clean-03").disposition_verdict not in {"repair_failed", "efficiency_issue"}
    overview = http.get(API + "/overview/weekly").json()
    assert overview["kpis"]["single_round_clean_pass"]["numerator"] == 30
    assert sum(p["occurrences_4w"] for p in overview["top_patterns"]) == 3
    # The winning set is recomputed when BA corrects costs, even for a previously assigned card.
    with Session(engine) as db, db.begin():
        db.get_one(HealingRound, ("clean-01", 1)).duration_sec = 9
        db.get_one(HealingRound, ("clean-29", 1)).duration_sec = 1000
        db.get_one(HealingRound, ("clean-03", 1)).duration_sec = 990
    board.run_week(WEEK)
    with Session(engine) as db:
        assert members(db) == {"clean-29", "clean-02", "clean-03"}


def test_legacy_control_members_cannot_supply_frequency_or_weekly_top(board, engine, http):
    with Session(engine) as db, db.begin():
        pattern(db, "legacy")
        for i in range(4):
            clean(db, f"base-{i}", 10, 100)
        task(db, "policy", tags=["POLICY_EXPECTED_HANDOFF"], final="skip")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        for c in db.scalars(select(AttributionCard)):
            c.pattern_id = "legacy"
    assert http.get(API + "/overview/weekly").json()["top_patterns"] == []
    board.run_week(WEEK)
    with Session(engine) as db:
        assert db.get_one(ProblemPattern, "legacy").occurrences_4w == 0
        assert all(c.pattern_id is None for c in db.scalars(select(AttributionCard)))
