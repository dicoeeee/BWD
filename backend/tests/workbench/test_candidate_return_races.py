"""Public evaluation → workbench → candidate workflow over real local receipts."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from candidate_rework_fixtures import SKILL, change_run, evaluated
from rework11_fixtures import reviewer, s8_repos
from s8_fixtures import EVAL, WB, checked
from sqlalchemy.orm import Session

from bwd.adapters.mock.eval_service_mock import EvalServiceMock
from bwd.kernel.models.legacy_eval import EvalRun

__all__ = ["evaluated", "reviewer", "s8_repos"]


def test_previous_pass_and_concurrent_release_cannot_revive_returned_candidate(
    reviewer, evaluated, engine, monkeypatch
):
    from threading import Event

    from bwd.domains.workbench.facade import Proposals

    a, b, c, body = evaluated
    old = body["batch_run_id"]
    new = "plugin-failed-again"
    release = "/api/v1/releases"
    publish = {
        "release_kind": "standard",
        "skill_id": SKILL,
        "batch_run_id": old,
        "proposal_ids": [a["proposal_id"], b["proposal_id"]],
    }
    gate = checked(reviewer.get(EVAL + "/batches/" + old))
    assert gate["gate_status"] == "PASS"
    elig = checked(reviewer.get(release + "/eligibility", params={"batch_run_id": old}))
    assert elig["eligible"], elig["reasons"]
    checked(reviewer.post(EVAL + "/batches", json=body | {"batch_run_id": new}))
    failed = change_run(engine, new, "failed")
    url = EVAL + "/batches/" + new
    view = checked(reviewer.get(url + "/rework"))
    pin = next(p for p in view["proposals"] if p["proposal_id"] == a["proposal_id"])
    request = dict(
        s8b_receipt_id=c["receipt_id"],
        proposals=[{k: pin[k] for k in ("proposal_id", "revision", "s8a_receipt_id")}],
        run_ids=[failed],
        reason="只修复漏跑集成测试的插件",
    )
    entered, proceed, release_check = Event(), Event(), Event()
    original = Proposals.return_revisions

    def hold(*args):
        value = original(*args)
        entered.set()
        assert proceed.wait(10)
        return value

    monkeypatch.setattr(Proposals, "return_revisions", staticmethod(hold))
    lookup = Proposals.lookup

    def observe(self, *args, **kwargs):
        if kwargs.get("admission") is not None:
            release_check.set()
        return lookup(self, *args, **kwargs)

    monkeypatch.setattr(Proposals, "lookup", observe)

    with ThreadPoolExecutor(2) as pool:
        returned = pool.submit(reviewer.post, url + "/return", json=request)
        assert entered.wait(10)
        publishing = pool.submit(reviewer.post, release, json=publish)
        try:
            assert release_check.wait(10)
        finally:
            proceed.set()
        checked(returned.result())
        denied = publishing.result()
    assert denied.status_code == 409 and "退回" in denied.text
    assert not checked(reviewer.get(release + "/eligibility", params={"batch_run_id": old}))[
        "eligible"
    ]
    assert checked(reviewer.get(EVAL + "/batches/" + old))["gate_status"] == "PASS"
    assert checked(reviewer.get(url + "/rework"))["returned"]["batch_run_id"] == new
    # An old host callback can update its own storage, never the archived decision.
    with Session(engine) as db, db.begin():
        r = db.get_one(EvalRun, failed)
        r.host_receipt_json = None
        r.host_receipt_version = None
    assert checked(reviewer.get(url))["gate_status"] == "BLOCK"


@pytest.mark.parametrize("stage", ["pending", "PENDING_MANUAL_CONFIRM"])
def test_existing_release_has_priority_and_returns_record_link(reviewer, evaluated, engine, stage):
    from bwd.kernel.models import Release

    a, b, c, body = evaluated
    key = body["batch_run_id"]
    failed = change_run(engine, key, "failed")
    with Session(engine) as db, db.begin():
        db.add(
            Release(
                release_id="publishing-first",
                release_kind="standard",
                skill_id=SKILL,
                batch_run_id=key,
                created_by="reviewer",
                pending_operation="activate",
                status=stage,
                target_skill_version=c["candidate_tag"],
                proposal_ids=[a["proposal_id"], b["proposal_id"]],
                is_kb_only=False,
                target_snapshot_id=c["candidate_snapshot_id"],
            )
        )
    url = EVAL + "/batches/" + key
    data = checked(reviewer.get(url + "/rework"))
    assert data["release_id"] == "publishing-first" and not data["can_return"]
    pin = data["proposals"][0]
    response = reviewer.post(
        url + "/return",
        json=dict(
            s8b_receipt_id=c["receipt_id"],
            proposals=[{k: pin[k] for k in ("proposal_id", "revision", "s8a_receipt_id")}],
            run_ids=[failed],
            reason="复核在途状态",
        ),
    )
    assert response.status_code == 409 and "publishing-first" in response.text
    assert any(
        r["receipt_id"] == c["receipt_id"] for r in checked(reviewer.get(WB + "/s8b/receipts"))
    )


def test_lost_retry_response_resumes_the_same_partial_dispatch(
    reviewer, evaluated, engine, monkeypatch
):
    from bwd.kernel.errors import ConflictError

    _, _, candidate, template = evaluated
    key = template["batch_run_id"]
    change_run(engine, key, "missing")
    url = EVAL + "/batches/" + key
    body = {"s8b_receipt_id": candidate["receipt_id"]}
    real = EvalServiceMock.trigger_run
    count = 0

    def interrupted(self, request):
        nonlocal count
        if request.batch_run_id and request.batch_run_id.startswith("retry-"):
            count += 1
            if count == 2:
                raise ConflictError("模拟响应中断")
        return real(self, request)

    with monkeypatch.context() as patch:
        patch.setattr(EvalServiceMock, "trigger_run", interrupted)
        assert reviewer.post(url + "/retry", json=body).status_code == 409
    saved = checked(reviewer.get(url + "/rework"))
    assert saved["retry_batch_id"] and saved["can_resume"]
    restarted = checked(reviewer.post(url + "/retry", json=body))
    assert restarted["batch_run_id"] == saved["retry_batch_id"]
    report = checked(reviewer.get(EVAL + "/batches/" + restarted["batch_run_id"]))
    assert report["gate_status"] == "PASS" and len(report["runs"]) == report["total_executions"]
    assert checked(reviewer.get(url))["gate_status"] == "INCONCLUSIVE"


def test_release_reserved_first_wins_against_return(reviewer, evaluated, engine, monkeypatch):
    from threading import Event

    from bwd.domains.release.facade import Releases

    a, b, c, body = evaluated
    old = body["batch_run_id"]
    new = "other-completed-failure"
    checked(reviewer.post(EVAL + "/batches", json=body | {"batch_run_id": new}))
    failed = change_run(engine, new, "failed")
    url = EVAL + "/batches/" + new
    v = checked(reviewer.get(url + "/rework"))
    pick = next(p for p in v["proposals"] if p["proposal_id"] == a["proposal_id"])
    started, release = Event(), Event()
    original = Releases._drive

    def pause(self, *args, **kwargs):
        started.set()
        assert release.wait(15)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Releases, "_drive", pause)
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(
            reviewer.post,
            "/api/v1/releases",
            json={
                "release_kind": "standard",
                "skill_id": SKILL,
                "batch_run_id": old,
                "proposal_ids": [a["proposal_id"], b["proposal_id"]],
            },
        )
        try:
            assert started.wait(15)
            rejected = reviewer.post(
                url + "/return",
                json={
                    "s8b_receipt_id": c["receipt_id"],
                    "reason": "不能与发布并发",
                    "proposals": [
                        {k: pick[k] for k in ("proposal_id", "revision", "s8a_receipt_id")}
                    ],
                    "run_ids": [failed],
                },
            )
            assert rejected.status_code == 409
            linked = checked(reviewer.get(url + "/rework"))
            assert (
                linked["release_id"]
                and linked["returned"] is None
                and linked["release_id"] in rejected.text
            )
        finally:
            release.set()
        published = checked(pending.result())
    assert published["status"] == "completed" and published["release_id"] == linked["release_id"]


def test_archiving_skill_and_mixed_evidence_never_authorize_return(reviewer, evaluated, engine):
    from sqlalchemy import select

    from bwd.kernel.models import Skill
    from bwd.kernel.models.legacy_eval import EvalRun

    a, _, c, body = evaluated
    key = body["batch_run_id"]
    url = EVAL + "/batches/" + key
    failed = change_run(engine, key, "failed")
    with Session(engine) as db, db.begin():
        other = db.scalars(
            select(EvalRun).filter_by(
                batch_run_id=key, arm="candidate", sample_id="integration-control"
            )
        ).one()
        other.host_receipt_json = None
        other.host_receipt_version = None
        unknown = other.run_uuid
    view = checked(reviewer.get(url + "/rework"))
    assert view["gate_status"] == "BLOCK"
    pin = next(p for p in view["proposals"] if p["proposal_id"] == a["proposal_id"])
    req = {
        "s8b_receipt_id": c["receipt_id"],
        "proposals": [{k: pin[k] for k in ("proposal_id", "revision", "s8a_receipt_id")}],
        "run_ids": [unknown],
        "reason": "不完整回执",
    }
    assert reviewer.post(url + "/return", json=req).status_code == 409
    with Session(engine) as db, db.begin():
        db.get_one(Skill, SKILL).status = "archived"
    view = checked(reviewer.get(url + "/rework"))
    assert not view["can_return"] and not view["can_retry"]
    assert reviewer.post(url + "/return", json=req | {"run_ids": [failed]}).status_code == 409


def test_return_reason_and_derived_discussion_follow_all_constituents(reviewer, evaluated, engine):
    from bwd.kernel.models import ImprovementProposal

    a, b, c, body = evaluated
    key = body["batch_run_id"]
    url = EVAL + "/batches/" + key
    failed = change_run(engine, key, "failed")
    v = checked(reviewer.get(url + "/rework"))
    req = {
        "s8b_receipt_id": c["receipt_id"],
        "proposals": [
            {k: p[k] for k in ("proposal_id", "revision", "s8a_receipt_id")} for p in v["proposals"]
        ],
        "run_ids": [failed],
        "reason": "仅有关联项目授权才能读的退回说明",
    }
    checked(reviewer.post(url + "/return", json=req))
    chat = WB + "/discussions/proposal/" + a["proposal_id"]
    scope = {"skill_id": SKILL}
    assert req["reason"] in str(checked(reviewer.get(chat, params=scope)))
    with Session(engine) as db, db.begin():
        sibling = db.get_one(ImprovementProposal, b["proposal_id"])
        sibling.recommended_eval_tags = sibling.recommended_eval_tags | {
            "file_scopes": ["project:private/hidden"]
        }
    listing = checked(reviewer.get(WB + "/proposals", params=scope))
    assert req["reason"] not in str(listing) and a["proposal_id"] not in {
        p["proposal_id"] for p in listing
    }
    assert reviewer.get(chat, params=scope).status_code == 404
    assert reviewer.post(url + "/return", json=req).status_code in (404, 409)
    assert req["reason"] not in str(checked(reviewer.get(url + "/rework")))


def test_partial_batch_cannot_add_trials_after_later_return(
    reviewer, evaluated, engine, monkeypatch
):
    from bwd.kernel.errors import ConflictError

    a, _, c, body = evaluated
    source = body["batch_run_id"]
    url = EVAL + "/batches/" + source
    change_run(engine, source, "missing")
    original = EvalServiceMock.trigger_run

    def partial(self, request):
        if request.batch_run_id != source and request.arm == "candidate":
            raise ConflictError("模拟部分派发")
        return original(self, request)

    token = {"s8b_receipt_id": c["receipt_id"]}
    with monkeypatch.context() as patch:
        patch.setattr(EvalServiceMock, "trigger_run", partial)
        assert reviewer.post(url + "/retry", json=token).status_code == 409
        assert (
            reviewer.post(
                EVAL + "/batches", json=body | {"batch_run_id": "ordinary-partial"}
            ).status_code
            == 409
        )
    retried = checked(reviewer.get(url + "/rework"))["retry_batch_id"]
    old = checked(reviewer.get(EVAL + "/batches/" + retried))
    assert len(old["runs"]) == 1
    key = "later-failed"
    new = EVAL + "/batches/" + key
    checked(reviewer.post(EVAL + "/batches", json=body | {"batch_run_id": key}))
    failed = change_run(engine, key, "failed")
    view = checked(reviewer.get(new + "/rework"))
    pin = next(v for v in view["proposals"] if v["proposal_id"] == a["proposal_id"])
    checked(
        reviewer.post(
            new + "/return",
            json=token
            | {
                "proposals": [{k: pin[k] for k in ("proposal_id", "revision", "s8a_receipt_id")}],
                "run_ids": [failed],
                "reason": "修复插件",
            },
        )
    )
    assert reviewer.post(url + "/retry", json=token).status_code == 409
    assert (
        reviewer.post(
            EVAL + "/batches", json=body | {"batch_run_id": "ordinary-partial"}
        ).status_code
        == 409
    )
    assert len(checked(reviewer.get(EVAL + "/batches/" + retried))["runs"]) == 1
    assert len(checked(reviewer.get(EVAL + "/batches/ordinary-partial"))["runs"]) == 1
