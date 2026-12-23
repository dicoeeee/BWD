"""Public evaluation → workbench → candidate workflow over real local receipts."""

from concurrent.futures import ThreadPoolExecutor

from candidate_rework_fixtures import SAMPLE, SKILL, change_run, evaluated
from plugin_evaluation_fixture import ALL_CHECKS
from rework11_fixtures import reviewer, s8_repos
from s8_fixtures import EVAL, WB, bind, checked, review, verify

__all__ = ["evaluated", "reviewer", "s8_repos"]


def test_retry_same_candidate_keeps_original_report_and_recovers_double_submit(
    reviewer, evaluated, engine
):
    _, _, c, body = evaluated
    url = EVAL + "/batches/" + body["batch_run_id"]
    assert reviewer.get(url + "/rework").status_code == 200
    change_run(engine, body["batch_run_id"], "missing")
    original = checked(reviewer.get(url))
    assert original["gate_status"] == "INCONCLUSIVE", original["gate_report_json"]["gate_reasons"]
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(
                lambda _: checked(
                    reviewer.post(url + "/retry", json={"s8b_receipt_id": c["receipt_id"]})
                ),
                range(2),
            )
        )
    assert results[0]["batch_run_id"] == results[1]["batch_run_id"] != body["batch_run_id"]
    assert results[0]["retry_of_batch_id"] == body["batch_run_id"]
    assert results[0]["s8b_receipt_id"] == c["receipt_id"]
    assert checked(reviewer.get(url)) == original
    again = checked(reviewer.get(EVAL + "/batches/" + results[0]["batch_run_id"]))
    assert again["runs"] and not {r["run_uuid"] for r in again["runs"]} & {
        r["run_uuid"] for r in original["runs"]
    }


def test_return_selected_only_repair_same_proposal_and_recheck(
    reviewer, s8_repos, evaluated, engine, monkeypatch, tmp_path
):
    from bwd.apps import bootstrap
    from bwd.apps.worker.main import run_discussion
    from bwd.kernel.settings import Settings

    a, b, c, body = evaluated
    url = EVAL + "/batches/" + body["batch_run_id"]
    failed = change_run(engine, body["batch_run_id"], "failed")
    detail = checked(reviewer.get(url))
    assert detail["gate_status"] == "BLOCK", detail["gate_report_json"]["gate_reasons"]
    view = checked(reviewer.get(url + "/rework"))
    pin = next(p for p in view["proposals"] if p["proposal_id"] == a["proposal_id"])
    request = {
        "s8b_receipt_id": c["receipt_id"],
        "proposals": [
            {
                "proposal_id": pin["proposal_id"],
                "revision": pin["revision"],
                "s8a_receipt_id": pin["s8a_receipt_id"],
            }
        ],
        "run_ids": [failed],
        "reason": "构建插件漏跑必过集成测试",
    }
    assert reviewer.post(
        url + "/return", json=request, headers={"x-bwd-user": "alpha-dev"}
    ).status_code in (403, 404)
    assert (
        reviewer.post(url + "/return", json=request | {"run_ids": ["unrelated"]}).status_code == 409
    )
    returned = checked(reviewer.post(url + "/return", json=request))
    assert checked(reviewer.post(url + "/return", json=request)) == returned
    assert checked(reviewer.get(url)) == detail
    assert c["receipt_id"] not in [
        x["receipt_id"] for x in checked(reviewer.get(WB + "/s8b/receipts"))
    ]
    assert (
        reviewer.post(EVAL + "/batches", json=body | {"batch_run_id": "old-tag"}).status_code == 409
    )
    rows = {r["proposal_id"]: r for r in checked(reviewer.get(WB + "/proposals"))}
    assert (
        rows[a["proposal_id"]]["status"] == "draft"
        and rows[b["proposal_id"]]["status"] == "approved"
    )
    assert review(reviewer, rows[a["proposal_id"]]).status_code == 409
    scope = {"skill_id": SKILL}
    chat = WB + "/discussions/proposal/" + a["proposal_id"]
    context = checked(reviewer.get(chat, params=scope))
    ref = next(r for r in context["references"] if r.get("run_uuid") == failed)
    assert ref["batch_run_id"] == body["batch_run_id"] and SAMPLE in ref["text"]
    monkeypatch.setattr(run_discussion, "apply_async", lambda *args, **kw: None)
    t = checked(
        reviewer.post(
            chat + "/turns",
            params=scope,
            json={
                "client_id": "new-work",
                "kind": "draft",
                "text": ALL_CHECKS,
                "references": [ref["ref"]],
                "expected_version": context["evidence_version"],
            },
        )
    )
    bootstrap.build_discussion_runner(Settings(discussion_dir=tmp_path), engine=engine).run(
        checked(reviewer.get(chat, params=scope))["discussion_id"]
    )
    draft = WB + "/drafts/" + t["turn_id"]
    revision = checked(
        reviewer.post(
            draft + "/apply",
            params=scope,
            json=checked(reviewer.get(draft, params=scope))["expected"],
        )
    )
    assert (
        revision["proposal_id"] == a["proposal_id"]
        and revision["revision"] == 2
        and revision["s8a_receipt_id"] != a["s8a_receipt_id"]
    )
    current = next(
        r for r in checked(reviewer.get(WB + "/proposals")) if r["proposal_id"] == a["proposal_id"]
    )
    checked(review(reviewer, current))
    second = checked(verify(reviewer, a, b))
    assert second["receipt_id"] != c["receipt_id"]
    before, after = [
        {p["proposal_id"]: p for p in value["proposal_revisions"]} for value in (c, second)
    ]
    assert before[b["proposal_id"]] == after[b["proposal_id"]]
    assert after[a["proposal_id"]]["revision"] == 2
    new = checked(
        reviewer.post(EVAL + "/batches", json=bind(body | {"batch_run_id": "rework-new"}, second))
    )
    change_run(engine, new["batch_run_id"], "fixed")
    new = checked(reviewer.get(EVAL + "/batches/" + new["batch_run_id"]))
    assert new["s8b_receipt_id"] == second["receipt_id"] and new["gate_status"] == "PASS", new[
        "gate_report_json"
    ]["gate_reasons"]
    assert (
        reviewer.post(EVAL + "/batches", json=body | {"batch_run_id": "old-again"}).status_code
        == 409
    )
