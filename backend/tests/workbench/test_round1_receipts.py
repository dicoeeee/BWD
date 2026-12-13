import pytest
from rework11_fixtures import reviewer, s8_repos, snapshot
from s8_fixtures import EVAL, GENERIC, NOTE, SKILL, WB, bind, checked, manual, patch, review, verify
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bwd.adapters.mock.skill_harness import MiniFixtureHarness
from bwd.kernel.models import S8CheckReceipt, Skill
from bwd.kernel.models.legacy_eval import EvalRun

__all__ = ["s8_repos", "reviewer"]


def illegal_isolation(stages):
    return stages | {"isolation": stages["isolation"] | {"skipped": 1, "skipped_ids": ["MINI-002"]}}


def skip_isolation(monkeypatch):
    suite = MiniFixtureHarness.run_offline_suite

    def run(self, *args, **kwargs):
        result = suite(self, *args, **kwargs)
        return result.model_copy(
            update={"check_summary_json": illegal_isolation(result.check_summary_json)}
        )

    monkeypatch.setattr(MiniFixtureHarness, "run_offline_suite", run)


def test_s8a_rejects_undeclared_isolation_skip(reviewer, s8_repos, monkeypatch):
    skip_isolation(monkeypatch)
    p = checked(manual(reviewer, s8_repos))
    assert p["status"] == "s8a_blocked" and "skip" in p["blocking_error"]


def test_s8b_rejects_undeclared_isolation_skip(reviewer, s8_repos, monkeypatch):
    p = checked(manual(reviewer, s8_repos))
    checked(review(reviewer, p))
    skip_isolation(monkeypatch)
    result = verify(reviewer, p)
    assert result.status_code == 409 and "skip" in result.json()["message"]
    assert checked(reviewer.get(WB + "/s8b/receipts")) == []
    snapshot("isolation-s8b", result)


def test_allowed_isolation_skip_passes(s8_repos, demo_targets, monkeypatch):
    from fastapi.testclient import TestClient

    from bwd.apps.api.main import create_app

    engine, _, _ = demo_targets
    with Session(engine) as db, db.begin():
        db.get_one(Skill, "ci-self-healing").allowed_skips = ["MINI-002"]
    skip_isolation(monkeypatch)
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as http:
        p = checked(manual(http, s8_repos))
        checked(review(http, p))
        r = checked(verify(http, p))
        assert checked(http.get(WB + "/s8b/receipts")) == [r]


def test_invalid_old_isolation_proof_cannot_be_reused(reviewer, s8_repos, engine):
    p = checked(manual(reviewer, s8_repos))
    with Session(engine) as db, db.begin():
        r = db.get_one(S8CheckReceipt, p["s8a_receipt_id"])
        r.check_summary_json = illegal_isolation(r.check_summary_json)
    p = checked(manual(reviewer, s8_repos))
    assert p["status"] == "pending_review"
    with Session(engine) as db:
        assert not db.get_one(S8CheckReceipt, p["s8a_receipt_id"]).cache_reused


def test_list_and_standard_gate_reject_bad_historic_isolation(reviewer, s8_repos, engine):
    p = checked(manual(reviewer, s8_repos))
    checked(review(reviewer, p))
    r = checked(verify(reviewer, p))
    with Session(engine) as db, db.begin():
        receipt = db.get_one(S8CheckReceipt, r["receipt_id"])
        receipt.check_summary_json = illegal_isolation(receipt.check_summary_json)
    result = reviewer.get(WB + "/s8b/receipts")
    body = bind(
        dict(
            batch_run_id="tampered",
            dataset_version="unused",
            gate_rule_version="v1",
            dataset_manifest_sha256="a" * 64,
            optimization_goal="efficiency",
            baseline_skill_ref={
                k: r[k] for k in ("generic_skill_sha256", "enterprise_bundle_sha256")
            },
        ),
        r,
    )
    gate = reviewer.post(EVAL + "/batches", json=body)
    assert checked(result) == [] and gate.status_code == 409
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(EvalRun)) == 0
    snapshot("isolation-read-gate", result, gate, attempts=0)


@pytest.mark.parametrize("spec_confirmation", [False, True])
def test_approve_409_rolls_back_notes_diff_confirmations_and_receipt(
    reviewer, s8_repos, engine, monkeypatch, spec_confirmation
):
    if spec_confirmation:
        p = checked(
            manual(
                reviewer, s8_repos, SKILL, repo=GENERIC, change=lambda s: s.replace("确认", "核对")
            )
        )
        assert p["status"] == "NEEDS_SPEC_REVIEW"
        extra = {"confirmed_clause_ids": [i["behavior_id"] for i in p["spec_review_items"]]}
        monkeypatch.setattr(MiniFixtureHarness, "mode", "check_fail")
    else:
        p = checked(manual(reviewer, s8_repos, NOTE, repo=GENERIC, change=lambda s: s + "\n"))
        assert p["status"] == "pending_review"
        old = (s8_repos.root / GENERIC / NOTE).read_text()
        extra = {"git_diff_text": patch(NOTE, old, "MR-only\n")}

    def receipts():
        with Session(engine) as db:
            return db.scalar(select(func.count()).select_from(S8CheckReceipt))

    count = receipts()
    response = review(reviewer, p, reviewer_note="must roll back", **extra)
    assert response.status_code == 409
    listing = reviewer.get(WB + "/proposals")
    assert checked(listing) == [p] and receipts() == count
    snapshot(
        "review-rollback-" + ("spec" if spec_confirmation else "edit"),
        response,
        listing,
        previous_receipt=p["s8a_receipt_id"],
        receipts=count,
    )


def test_approval_of_full_and_cached_s8a_requires_valid_isolation(reviewer, s8_repos, engine):
    full = checked(manual(reviewer, s8_repos))
    cached = checked(manual(reviewer, s8_repos))
    with Session(engine) as db, db.begin():
        assert db.get_one(S8CheckReceipt, cached["s8a_receipt_id"]).cache_reused
        proof = db.get_one(S8CheckReceipt, full["s8a_receipt_id"])
        proof.check_summary_json = illegal_isolation(proof.check_summary_json)
    assert [review(reviewer, p).status_code for p in (full, cached)] == [409, 409]
