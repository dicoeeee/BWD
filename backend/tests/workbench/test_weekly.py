from sqlalchemy import select
from sqlalchemy.orm import Session
from workbench_fixtures import API, REVIEW, WEEK, card, task

from bwd.adapters.mock.auth import MockHeaderAuth
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.models import AttributionCard, HealingRound


def ratio(n, d):
    return {"numerator": n, "denominator": d, "rate": n / d if d else None}


def test_weekly_defaults_and_zero_denominators_before_analysis(http, engine):
    route = API + "/overview/weekly"
    result = http.get(route)
    assert result.status_code == 200
    empty = result.json()
    assert empty["available_weeks"] == [] and empty["week_key"] is None
    assert empty["kpis"]["single_round_clean_pass"] == ratio(0, 0)
    with Session(engine) as db, db.begin():
        task(db, "before", days=-1)
        task(db, "latest", days=6, category="toolchain")
        task(db, "next", days=7, project="secret")
        task(db, "private", days=14, product="beta")
    selected = http.get(route, params={"primary_category": "toolchain"}).json()
    assert selected["week_key"] == WEEK and selected["available_weeks"] == [WEEK, "2026-W47"]
    assert selected["task_count"] == 1
    assert http.get(route, params={"week_key": "2026-W99"}).status_code == 422
    assert http.get(route, params={"week_key": "2025-W53"}).status_code == 422


def test_overview_filters_signals_kpis_patterns_and_release_comparison(board, engine, http):
    tags = [
        "LOCAL_PASS_OUTER_FAIL@round1",
        "LOCAL_PASS_OUTER_FAIL@round2",
        "MULTI_ROUND_SUCCESS",
        "MANIFEST_ERROR",
    ]
    with Session(engine) as db, db.begin():
        task(db, "prior", days=-7)
        task(db, "clean", tags=["SINGLE_ROUND_CLEAN_PASS"], final="success", first_outer="success")
        task(db, "eventual", rounds=3, tags=tags, final="success", release="R2")
        task(db, "plain", category="other", release="R2", tags=["MANIFEST_ERROR"])
        task(db, "private-pattern", product="beta", category="private", tags=["MANIFEST_ERROR"])
        task(db, "private-project", project="secret", release="private-release")
    board.run_week(WEEK)

    def get(**params):
        return http.get(API + "/overview/weekly", params=params).json()

    week = get()
    assert week["task_count"] == 3
    kpi = week["kpis"]
    assert kpi["round1_outer_fail"] == ratio(2, 3)
    assert kpi["round1_local_pass_outer_fail"] == ratio(1, 3)
    assert kpi["single_round_clean_pass"] == ratio(1, 3)
    assert kpi["multi_round_outer_success"] == ratio(1, 1)
    assert kpi["outer_success"] == ratio(2, 3)
    assert sum(r["count"] for r in week["signal_distribution"]) == 6
    assert {r["release_id"] for r in week["release_comparison"]} == {"R1", "R2"}
    assert len(week["top_patterns"]) == 2
    assert "private" not in str(week)
    for params, size, patterns in [
        ({"primary_category": "other"}, 1, 1),
        ({"release_id": "R1"}, 1, 0),
        ({"release_id": "R2", "primary_category": "build"}, 1, 1),
        ({"release_id": "unknown"}, 0, 0),
    ]:
        filtered = get(**params)
        assert filtered["available_weeks"] == week["available_weeks"]
        assert filtered["release_comparison"] == week["release_comparison"]
        assert filtered["task_count"] == size and len(filtered["top_patterns"]) == patterns
        if params.get("primary_category") == "other":
            assert filtered["signal_distribution"] == [
                {"primary_category": "other", "signal_tag": "MANIFEST_ERROR", "count": 1}
            ]
        if not size:
            assert filtered["signal_distribution"] == []
            assert filtered["kpis"]["round1_outer_fail"] == ratio(0, 0)


def test_sampling_600_cap_strata_and_rerun_preserves_grades(board, engine, http):
    with Session(engine) as db, db.begin():
        for i in range(600):
            opts = {"fp": "uncertain-tool"} if i > 594 else {}
            tags = ["MANIFEST_ERROR"] if i == 594 else []
            task(db, f"bulk-{i:03}", tags=tags, **opts)
    board.run_week(WEEK)
    route = API + "/audit-sample"
    sample = http.get(route).json()
    first = {r["card_id"] for r in sample["items"]}
    assert 15 <= len(first) <= 20
    assert any(r["confidence"] == "low" for r in sample["items"])
    assert any(r["healing_task_id"] == "bulk-594" for r in sample["items"])
    assert sample["accuracy"] == {"label": "已抽检样本准确率", **ratio(0, 0)}
    for key, grade in zip(sorted(first)[:2], [True, False], strict=True):
        res = http.post(
            f"{route}/{key}",
            headers=REVIEW,
            json={"human_audit_accurate": grade, "human_audit_note": "核对日志"},
        )
        assert res.status_code == 200
    with Session(engine) as db, db.begin():
        task(db, "late-high-risk", tags=["MANIFEST_ERROR"])
    board.run_week(WEEK)
    second = http.get(route).json()
    assert {r["card_id"] for r in second["items"]} == first
    assert second["accuracy"] == {"label": "已抽检样本准确率", **ratio(1, 2)}
    with Session(engine) as db:
        assert db.scalars(
            select(AttributionCard.human_audit_note).where(
                AttributionCard.human_audit_accurate.is_not(None)
            )
        ).all() == ["核对日志", "核对日志"]


def test_short_queue_and_reviewer_scope_protect_task_and_evidence(board, engine, http, monkeypatch):
    original = MockHeaderAuth.resolve_caller

    def scoped(self, headers):
        if headers.get("x-bwd-user") == "limited":
            return TrustedCallerIdentity(
                user_id="limited",
                allowed_products={"alpha"},
                allowed_projects={"core"},
                is_bwd_reviewer=True,
            )
        return original(self, headers)

    monkeypatch.setattr(MockHeaderAuth, "resolve_caller", scoped)
    with Session(engine) as db, db.begin():
        for key, product, project in [
            ("mine", "alpha", "core"),
            ("private-beta", "beta", "core"),
            ("private-project", "alpha", "web"),
        ]:
            task(db, key, product=product, project=project)
    board.run_week(WEEK)
    route = API + "/audit-sample"
    body = {"human_audit_accurate": True, "human_audit_note": "checked"}
    mine = http.get(route).json()
    assert [c["healing_task_id"] for c in mine["items"]] == ["mine"]
    assert "private-" not in str(mine)
    all_cards = http.get(route, headers=REVIEW).json()["items"]
    assert len(all_cards) == 3
    assert http.post(f"{route}/{mine['items'][0]['card_id']}", json=body).status_code == 403
    for row in all_cards:
        response = http.post(
            f"{route}/{row['card_id']}", json=body, headers={"x-bwd-user": "limited"}
        )
        assert response.status_code == (200 if row["healing_task_id"] == "mine" else 404)
        if row["healing_task_id"] != "mine":
            assert (
                http.post(
                    f"{route}/{row['card_id']}",
                    headers={"x-bwd-user": "limited"},
                    json={**body, "expected_analysis_digest": "stale"},
                ).status_code
                == 404
            )
    with Session(engine) as db:
        assert card(db, "mine").human_audit_accurate
        assert card(db, "private-beta").human_audit_accurate is None


def test_audit_sample_exposes_only_the_persisted_task_analysis_digest(board, engine, http):
    with Session(engine) as db, db.begin():
        task(db, "native")
        task(db, "legacy")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        anchor = card(db, "native").evidence_refs[0]
        # The archived report can change before S4 runs again.
        r = db.get_one(HealingRound, ("native", 1))
        r.parsed_report_sections = {**r.parsed_report_sections, "5": "晚到的报告更正"}
        legacy = card(db, "legacy")
        legacy.evidence_refs = [
            anchor,
            {"kind": "round", "healing_task_id": "legacy", "analysis_digest": "foreign-round"},
        ]
    route = API + "/audit-sample"
    items = {r["healing_task_id"]: r for r in http.get(route).json()["items"]}
    assert (
        items["native"]["analysis_digest"] == anchor["analysis_digest"] != anchor["context_digest"]
    )
    assert items["legacy"]["analysis_digest"] is None
    assert "foreign-round" not in str(items["legacy"])
    body = {"human_audit_accurate": True, "expected_analysis_digest": None}
    assert (
        http.post(f"{route}/{items['legacy']['card_id']}", headers=REVIEW, json=body).status_code
        == 200
    )
    assert (
        http.post(f"{route}/{items['native']['card_id']}", headers=REVIEW, json=body).status_code
        == 409
    )


def test_stale_audit_grade_after_reattribution_cannot_replace_current_review(board, engine, http):
    with Session(engine) as db, db.begin():
        task(db, "review")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        c = card(db, "review")
        url = f"{API}/audit-sample/{c.card_id}"
        prior = c.evidence_refs[0]
        r = db.get_one(HealingRound, ("review", 1))
        r.parsed_report_sections = {**r.parsed_report_sections, "5": "新一版取证说明"}
    board.run_week(WEEK)
    with Session(engine) as db:
        latest = card(db, "review").evidence_refs[0]
        assert prior["context_digest"] == latest["context_digest"]
        assert prior["analysis_digest"] != latest["analysis_digest"]
    current = {"human_audit_accurate": False, "human_audit_note": "本次复核"}
    assert http.post(url, headers=REVIEW, json=current).status_code == 200
    stale = {
        "human_audit_accurate": True,
        "human_audit_note": "旧页面",
        "expected_analysis_digest": prior["analysis_digest"],
    }
    assert http.post(url, headers=REVIEW, json=stale).status_code == 409
    with Session(engine) as db:
        c = card(db, "review")
        assert (c.human_audit_accurate, c.human_audit_note) == (False, "本次复核")
    saved = http.post(
        url, headers=REVIEW, json={**stale, "expected_analysis_digest": latest["analysis_digest"]}
    )
    assert saved.status_code == 200
    assert saved.json()["accuracy"]["rate"] == 1
    assert saved.json()["items"][0]["analysis_digest"] == latest["analysis_digest"]


def test_scoped_top_recomputes_four_week_counts_in_same_shared_pattern(board, engine, http):
    from workbench_fixtures import pattern

    with Session(engine) as db, db.begin():
        pattern(db, "shared")
        task(db, "alpha-old", days=-7)
        task(db, "alpha-now", release="R2")
        task(db, "beta-now", product="beta", release="R2")
        task(db, "other-project", project="web", release="R2")
    board.run_week(WEEK)
    route = API + "/overview/weekly"
    assert http.get(route).json()["top_patterns"] == []
    top = http.get(route, headers=REVIEW).json()["top_patterns"]
    assert [(p["pattern_id"], p["occurrences_4w"]) for p in top] == [("shared", 4)]
    released = http.get(route, headers=REVIEW, params={"release_id": "R2"}).json()["top_patterns"]
    assert released[0]["occurrences_4w"] == 3 and released[0]["priority_score"] == 6


def test_weekly_accuracy_uses_the_assigned_sample_week_after_ba_corrects_timestamp(
    board, engine, http
):
    from datetime import timedelta

    from bwd.kernel.models import HealingTask

    with Session(engine) as db, db.begin():
        task(db, "corrected")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        card(db, "corrected").human_audit_accurate = True
        db.get_one(HealingTask, "corrected").task_started_at += timedelta(weeks=1)
    latest = http.get(API + "/overview/weekly").json()
    assert latest["week_key"] == "2026-W49"
    assert latest["attribution_accuracy"]["denominator"] == 0
    previous = http.get(API + "/audit-sample", params={"week_key": WEEK}).json()
    assert previous["accuracy"]["numerator"] == previous["accuracy"]["denominator"] == 1
    original_week = http.get(API + "/overview/weekly", params={"week_key": WEEK}).json()
    assert original_week["attribution_accuracy"] == previous["accuracy"]
