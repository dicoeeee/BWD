from s8_fixtures import ENTERPRISE, WB, checked, manual, review, verify
from skill_fixtures import DEFAULT, register
from sqlalchemy.orm import Session
from workbench_fixtures import MONDAY, WEEK, RecordingAgent, card, pattern, task

from bwd.domains.workbench.facade import Workbench


def test_private_workbench_filter_is_indistinguishable_from_unknown(http):
    register(http, "private", access_scope="project:alpha/core")
    for route in (
        "patterns",
        "overview/weekly",
        "audit-sample",
        "proposals",
        "s8b/receipts",
        "configs",
    ):
        response = http.get(f"{WB}/{route}?skill_id=private", headers={"x-bwd-user": "beta"})
        assert response.status_code == 404, route
        assert http.get(f"{WB}/{route}?skill_id=private").status_code == 200, route


def test_merge_rejects_visible_cross_skill_family(http, engine):
    register(http, "other")
    with Session(engine) as db, db.begin():
        pattern(db, "source")
        pattern(db, "target").skill_id = "other"
    response = http.post(
        WB + "/patterns/merge", json={"source_pattern_id": "source", "target_pattern_id": "target"}
    )
    assert response.status_code == 409
    assert [p["pattern_id"] for p in checked(http.get(WB + "/patterns?skill_id=other"))] == [
        "target"
    ]


def test_foreign_task_cannot_reuse_graded_template(http, engine):
    register(http, "other")
    with Session(engine) as db, db.begin():
        task(db, "source")
        task(db, "same").skill_id = "other"

    def run(key):
        return checked(http.post(WB + "/pipeline/run", json={"skill_id": key, "week_key": WEEK}))

    run(DEFAULT)
    with Session(engine) as db, db.begin():
        card(db, "source").human_audit_accurate = True
    assert run("other")["task_count"] == 1
    with Session(engine) as db:
        assert card(db, "same").reused_from_card_id is None


def test_foreign_traffic_cannot_resolve_an_unchanged_pattern(http, engine, storage):
    register(http, "observed")
    with Session(engine) as db, db.begin():
        p = pattern(db, "pattern", status="released_observing")
        p.skill_id, p.observation_started_at = "observed", MONDAY
        task(db, "before", days=-4).skill_id = "observed"
        task(db, "after", days=4).skill_id = "observed"
        for n in range(3):
            task(db, f"outside-{n}", days=4, fp="unrelated")
    Workbench(engine, RecordingAgent(), storage).run_week("2026-W49", "observed")
    (result,) = checked(http.get(WB + "/patterns?skill_id=observed"))
    assert (result["occurrences_4w"], result["status"]) == (2, "not_improved")


def test_s8b_refuses_approved_proposals_from_two_skills(http, s8_repos):
    register(
        http,
        "other",
        eval_dir="evals/ci-self-healing",
        sealed_evidence_path="evals/ci-self-healing/sealed",
        enterprise_repo_id=ENTERPRISE,
    )
    proposals = []
    for skill_id in (DEFAULT, "other"):
        p = checked(manual(http, s8_repos, skill_id=skill_id))
        assert checked(review(http, p))["status"] == "approved"
        proposals.append(p)
    rejected = verify(http, *proposals)
    assert rejected.status_code == 409 and "mix Skills" in rejected.text
    for skill_id in (DEFAULT, "other"):
        (p,) = checked(http.get(WB + "/proposals", params={"skill_id": skill_id}))
        assert (p["skill_id"], p["status"]) == (skill_id, "approved")
        assert checked(http.get(WB + "/s8b/receipts", params={"skill_id": skill_id})) == []


def test_selected_pipeline_writes_only_its_own_proposal_and_audit_queue(http, engine):
    register(
        http,
        "other",
        eval_dir="evals/ci-self-healing",
        sealed_evidence_path="evals/ci-self-healing/sealed",
        enterprise_repo_id=ENTERPRISE,
    )
    with Session(engine) as db, db.begin():
        for n in range(3):
            task(db, f"other-{n}").skill_id = "other"
            task(db, f"default-{n}")
    data = checked(http.post(WB + "/pipeline/run?skill_id=other", json={"week_key": WEEK}))
    (top,) = data["top_patterns"]
    (p,) = checked(http.get(WB + "/proposals?skill_id=other"))
    assert top["skill_id"] == p["skill_id"] == "other"
    assert p["pattern_id"] == top["pattern_id"]
    assert {c["healing_task_id"] for c in p["evidence_cards"]} == {"other-0", "other-1", "other-2"}
    assert checked(http.get(WB + "/proposals")) == []
    assert not checked(http.get(WB + "/audit-sample"))["items"]
    audit = checked(http.get(WB + "/audit-sample?skill_id=other"))
    route = WB + "/audit-sample/" + audit["items"][0]["card_id"]
    graded = checked(http.post(route, json={"human_audit_accurate": True}))
    assert graded["accuracy"]["numerator"] == 1
    assert len(graded["items"]) == 3
