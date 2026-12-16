"""Ticket 15. Browser projections must use the analysis window, not wall time."""

from sqlalchemy.orm import Session
from workbench_fixtures import API, REVIEW, WEEK, pattern, task


def test_opposite_trends_scoped_denominators_and_aliases(engine, board, http):
    with Session(engine) as db, db.begin():
        for name, counts in [("up", (1, 2, 3, 4)), ("down", (4, 3, 2, 1))]:
            pattern(db, name, fp=name)
            for week, count in enumerate(counts, -3):
                for i in range(count):
                    task(db, f"{name}-{week}-{i}", days=7 * week, fp=name, rounds=2)
        task(db, "excluded", scheduler="infra_error")
        task(db, "handoff", tags=["POLICY_EXPECTED_HANDOFF"])
        task(db, "private", product="beta", project="web", fp="private")
        task(db, "old", days=-22, fp="up")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        task(db, "later", days=7)
    path = API + "/patterns"
    rows = {p["pattern_id"]: p for p in http.get(path).json()}
    for name, counts in [("up", [1, 2, 3, 4]), ("down", [4, 3, 2, 1])]:
        points = rows[name]["weekly_trend"]
        assert [v["week_key"] for v in points] == [f"2026-W{i}" for i in range(45, 49)]
        assert [v["count"] for v in points] == counts
        assert [v["total"] for v in points] == [5, 5, 5, 6]
        assert [v["rate"] for v in points] == [v["count"] / v["total"] for v in points]
        assert rows[name]["occurrences_4w"] == sum(counts)
    merged = http.post(
        path + "/merge", headers=REVIEW,
        json={"source_pattern_id": "down", "target_pattern_id": "up"},
    ).json()
    assert [v["count"] for v in merged["weekly_trend"]] == [5] * 4
    assert merged["weekly_trend"][-1]["total"] == 7
    after = {p["pattern_id"]: p for p in http.get(path).json()}
    assert after["up"]["occurrences_4w"] == 20
    assert [v["count"] for v in after["down"]["weekly_trend"]] == [0] * 4


def test_empty_weeks_and_review_context(demo_targets, engine, board, http):
    with Session(engine) as db, db.begin():
        pattern(db, "PAT-1")
        task(db, "only")
    board.run_week(WEEK)
    rows = http.get(API + "/patterns").json()
    assert [v["rate"] for v in rows[0]["weekly_trend"]] == [None, None, None, 1]
    assert rows == http.get(API + "/overview/weekly").json()["top_patterns"]
    queue = http.get(API + "/audit-sample").json()
    assert (queue["weekly_audit_cap"], queue["weekly_audit_cap_mode"]) == (20, "per_skill")
    assert queue["available_weeks"] == [WEEK]
    route = "/api/v1/skills/ci-self-healing"
    assert http.get(route).json()["is_bwd_reviewer"] is False
    assert http.get(route, headers=REVIEW).json()["is_bwd_reviewer"] is True
