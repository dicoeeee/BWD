"""Real scope, task counts, pinned evidence and optimistic human judgements."""

from datetime import timedelta

from s8_fixtures import s8_repos
from sqlalchemy.orm import Session
from workbench_fixtures import API, REVIEW, WEEK, pattern, task

from bwd.kernel.models import AttributionCard, HealingRound, HealingTask, ProblemPattern

__all__ = ["s8_repos"]


def add_member(db, key, owner, **kwargs):
    task(db, key, rounds=2, **kwargs)
    db.add(
        AttributionCard(
            card_id=key,
            healing_task_id=key,
            pattern_id=owner,
            primary_category="build",
            disposition_verdict="repair_failed",
            attribution_type="rule_defect",
            root_cause="JDK 不一致",
            correct_approach="使用目标镜像验证",
            improvement_target={"layer": "generic_skill"},
            error_fingerprint="jdk",
            confidence="high",
        )
    )


def test_reviewed_evidence_is_task_scoped_versioned_and_not_an_audit_grade(http, engine):
    with Session(engine) as db, db.begin():
        pattern(db, "jdk")
        db.flush()
        for n in range(6):
            add_member(db, f"hit-{n}", "jdk")
        for n in range(44):
            task(db, f"control-{n}", category=None)
    endpoint = API + "/patterns/jdk/evidence"
    selector = {"skill_id": "ci-self-healing", "week_key": WEEK}
    view = http.get(endpoint, params=selector | {"limit": 2})
    assert view.status_code == 200, view.text
    page = view.json()
    assert (page["eligible_tasks"], page["hits"], page["pending"], len(page["items"])) == (
        50,
        6,
        6,
        2,
    )
    for n, verdict in enumerate(("supports", "supports", "refutes")):
        entry = http.get(endpoint, params=selector | {"offset": n, "limit": 1}).json()["items"][0]
        payload = dict(
            skill_id="ci-self-healing",
            expected_source=entry["source_version"],
            expected_revision=0,
            round_no=2,
            verdict=verdict,
            note="已核对内外层工具链",
        )
        url = endpoint + "/" + entry["card_id"]
        assert http.post(url, json=payload).status_code == 403
        result = http.post(url, json=payload, headers=REVIEW)
        assert result.status_code == 200, result.text
        assert http.post(url, json=payload, headers=REVIEW).status_code == 409
    page = http.get(endpoint, params=selector).json()
    assert (page["supports"], page["refutes"], page["pending"]) == (2, 1, 3)
    with Session(engine) as db, db.begin():
        assert db.get_one(AttributionCard, "hit-0").human_audit_accurate is None
        db.get_one(HealingRound, ("hit-0", 2)).parsed_report_sections = {"5": "新版外验"}
    page = http.get(endpoint, params=selector).json()
    assert (page["supports"], page["pending"]) == (1, 4)
    old = page["items"][0]["history"][0]
    assert old["round"]["sections"]["5"] == "工具链核对记录"
    assert old["reviewed_by"] == "reviewer"


def test_merged_family_never_leaks_through_evidence_or_list(http, engine):
    with Session(engine) as db, db.begin():
        pattern(db, "root")
        db.flush()
        pattern(db, "alias").merged_into_pattern_id = "root"
        db.flush()
        add_member(db, "visible", "root")
        add_member(db, "hidden", "alias", product="beta", project="web")
    assert http.get(API + "/patterns/root/evidence").status_code == 404
    assert http.get(API + "/patterns/alias/evidence").status_code == 404
    assert http.get(API + "/improvements").json()["items"] == []
    rows = http.get(API + "/improvements", headers=REVIEW).json()["items"]
    assert [(row["pattern_id"], row["hits"]) for row in rows] == [("root", 2)]
    page = http.get(API + "/patterns/alias/evidence", headers=REVIEW).json()
    assert page["pattern_id"] == "root" and page["hits"] == 2


def test_improvement_list_shows_the_decision_for_its_pattern(s8_repos, http, engine):
    with Session(engine) as db, db.begin():
        pattern(db, "compiler-target")
    scope = {"skill_id": "ci-self-healing", "week_key": WEEK}
    path = API + "/discussions/pattern/compiler-target"
    discussion = http.get(path, params=scope, headers=REVIEW)
    assert discussion.status_code == 200, discussion.text
    decision = http.post(
        path + "/decisions",
        params=scope,
        headers=REVIEW,
        json={
            "client_id": "compiler-target-review",
            "kind": "awaiting_evidence",
            "text": "补充编译目标日志",
            "owner": "构建组",
            "expected_version": discussion.json()["evidence_version"],
        },
    )
    assert decision.status_code == 200, decision.text
    listing = http.get(API + "/improvements", params=scope, headers=REVIEW)
    assert listing.status_code == 200, listing.text
    [item] = listing.json()["items"]
    assert item["pattern_id"] == "compiler-target"
    assert item["discussion_decision"]["text"] == "补充编译目标日志"
    assert item["discussion_decision"] == decision.json()["decision"]


def test_premerge_judgement_keeps_its_original_source_without_counting_for_survivor(http, engine):
    with Session(engine) as db, db.begin():
        pattern(db, "before")
        pattern(db, "after")
        db.flush()
        add_member(db, "history", "before")
    path = API + "/patterns/before/evidence"
    entry = http.get(path, headers=REVIEW).json()["items"][0]
    body = dict(
        skill_id="ci-self-healing",
        expected_source=entry["source_version"],
        expected_revision=0,
        round_no=1,
        verdict="supports",
        note="核对原问题的任务记录",
    )
    assert http.post(path + "/history", json=body, headers=REVIEW).status_code == 200
    with Session(engine) as db, db.begin():
        db.get_one(ProblemPattern, "before").merged_into_pattern_id = "after"
    detail = http.get(path, headers=REVIEW).json()
    assert (detail["pattern_id"], detail["supports"], detail["pending"]) == ("after", 0, 1)
    entry = detail["items"][0]
    assert entry["history"][0]["pattern_id"] == "before"
    assert entry["history"][0]["source_version"] == body["expected_source"]
    assert entry["revision"] == 1
    assert http.post(path + "/history", json=body, headers=REVIEW).status_code == 409


def test_reassigned_and_detached_judgements_are_visible_only_in_authorized_original_history(
    http, engine
):
    with Session(engine) as db, db.begin():
        pattern(db, "first")
        pattern(db, "second")
        db.flush()
        add_member(db, "reassigned", "first")
        add_member(db, "detached", "first", product="beta", project="web")
    url = API + "/patterns/first/evidence"
    drafts = {}
    for entry in http.get(url, headers=REVIEW).json()["items"]:
        payload = dict(
            skill_id="ci-self-healing",
            expected_source=entry["source_version"],
            expected_revision=0,
            round_no=2,
            verdict="supports",
            note="已对照构建记录",
        )
        response = http.post(url + "/" + entry["card_id"], headers=REVIEW, json=payload)
        assert response.status_code == 200
        drafts[entry["card_id"]] = payload | {"expected_revision": 1}
    with Session(engine) as db, db.begin():
        db.get_one(AttributionCard, "reassigned").pattern_id = "second"
        db.get_one(AttributionCard, "detached").pattern_id = None
        db.get_one(HealingTask, "detached").product_id = "alpha"
        db.get_one(HealingTask, "detached").project_id = "core"
    current = http.get(url, headers=REVIEW).json()
    assert (current["hits"], current["supports"]) == (0, 0)
    moved = http.get(API + "/patterns/second/evidence", headers=REVIEW).json()
    assert (moved["hits"], moved["supports"], moved["pending"]) == (1, 0, 1)
    for card_id, draft in drafts.items():
        assert http.post(url + "/" + card_id, headers=REVIEW, json=draft).status_code == 409
    past = http.get(url + "/history", params={"week_key": WEEK, "limit": 1}, headers=REVIEW)
    assert past.status_code == 200, past.text
    first = past.json()
    assert first["total"] == 2 and len(first["items"]) == 1
    second = http.get(
        url + "/history", params={"week_key": WEEK, "limit": 1, "offset": 1}, headers=REVIEW
    ).json()
    assert {first["items"][0]["task_id"], second["items"][0]["task_id"]} == {
        "reassigned",
        "detached",
    }
    visible = http.get(url + "/history", params={"week_key": WEEK}).json()
    assert [item["task_id"] for item in visible["items"]] == ["reassigned"]
    assert visible["items"][0]["round"]["round_no"] == 2
    assert visible["items"][0]["round"]["sections"]["5"] == "工具链核对记录"
    assert http.get(API + "/patterns/second/evidence/history", headers=REVIEW).json()["total"] == 0
    with Session(engine) as db, db.begin():
        db.get_one(HealingTask, "reassigned").task_started_at += timedelta(weeks=1)
    assert http.get(url + "/history", params={"week_key": WEEK}).json()["total"] == 1
    with Session(engine) as db, db.begin():
        item = db.get_one(HealingTask, "reassigned")
        item.product_id, item.project_id = "beta", "web"
    assert http.get(url + "/history", params={"week_key": WEEK}).json()["total"] == 0
    with Session(engine) as db, db.begin():
        item = db.get_one(HealingTask, "reassigned")
        item.product_id, item.project_id = "restricted", "private"
    assert (
        http.get(url + "/history", params={"week_key": WEEK}, headers=REVIEW).json()["total"] == 1
    )
    assert (
        http.post(url + "/reassigned", headers=REVIEW, json=drafts["reassigned"]).status_code == 404
    )
