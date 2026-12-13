import pytest
from rework11_fixtures import publish_files, reviewer, s8_repos, snapshot
from s8_fixtures import GENERIC, GUIDE, checked, manual, review, verify
from sqlalchemy.orm import Session

from bwd.adapters.mock.skill_harness import MiniFixtureHarness
from bwd.kernel.models import S8CheckReceipt

__all__ = ["s8_repos", "reviewer"]


def test_enterprise_change_reuses_generic_proof_but_keeps_release_pinned(
    reviewer, s8_repos, engine, monkeypatch
):
    original = MiniFixtureHarness.run_offline_suite
    calls = []

    def count(self, *args, **kwargs):
        calls.append(1)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(MiniFixtureHarness, "run_offline_suite", count)
    previous = checked(manual(reviewer, s8_repos))
    checked(review(reviewer, previous))
    assert len(calls) == 1
    path = "projects/beta/web/" + GUIDE
    pin = publish_files(s8_repos, {path: "Updated verified case source.\n"}, verified=True)
    creation = manual(reviewer, s8_repos)
    current = checked(creation)
    with Session(engine) as db:
        proof = db.get_one(S8CheckReceipt, previous["s8a_receipt_id"])
        receipt = db.get_one(S8CheckReceipt, current["s8a_receipt_id"])
        assert (
            receipt.cache_reused
            and receipt.check_summary_json["generic_receipt_id"] == proof.receipt_id
        )
        assert proof.verified_baseline_json["verified_enterprise_commit"] != pin
        assert receipt.verified_baseline_json["verified_enterprise_commit"] == pin
        audit = [
            dict(
                receipt_id=r.receipt_id,
                cache_reused=r.cache_reused,
                generic_receipt_id=r.check_summary_json.get("generic_receipt_id"),
                verified_baseline=r.verified_baseline_json,
            )
            for r in (proof, receipt)
        ]
    approval = review(reviewer, current)
    checked(approval)
    stale = verify(reviewer, previous)
    assert stale.status_code == 409 and len(calls) == 1
    merged = verify(reviewer, current)
    candidate = checked(merged)
    assert len(calls) == 2
    files = s8_repos.host.read_tree(GENERIC, candidate["candidate_commit"])
    assert files["bundle/enterprise/" + path].content == b"Updated verified case source.\n"
    snapshot(
        "generic-cache",
        creation,
        approval,
        stale,
        merged,
        s8a_receipts=audit,
        full_suite_calls=len(calls),
    )


@pytest.mark.parametrize(
    "change,status", [("enterprise", 200), ("runtime", 409), ("allowed_skips", 409)]
)
def test_cached_approval_compares_the_full_generic_proof(
    reviewer, s8_repos, engine, change, status
):
    original = checked(manual(reviewer, s8_repos))
    cached = checked(manual(reviewer, s8_repos))
    with Session(engine) as db, db.begin():
        proof = db.get_one(S8CheckReceipt, original["s8a_receipt_id"])
        assert db.get_one(S8CheckReceipt, cached["s8a_receipt_id"]).cache_reused
        data = dict(proof.verified_baseline_json)
        if change == "enterprise":
            del data["verified_enterprise_commit"]  # Proof written before this audit field existed.
        elif change == "runtime":
            data["runtime_config"] = data["runtime_config"] | {"extra_setting": True}
        else:
            data["allowed_skips"] = ["extra-case"]
        proof.verified_baseline_json = data
    response = review(reviewer, cached)
    assert response.status_code == status, response.text
    retry = checked(manual(reviewer, s8_repos))
    with Session(engine) as db:
        assert db.get_one(S8CheckReceipt, retry["s8a_receipt_id"]).cache_reused == (status == 200)


def test_enterprise_validation_still_runs_on_a_generic_cache_hit(reviewer, s8_repos, engine):
    good = checked(manual(reviewer, s8_repos))
    publish_files(s8_repos, {"enterprise-policy.json": '{"ban_rules":false}\n'}, verified=True)
    result = manual(reviewer, s8_repos)
    p = checked(result)
    assert p["status"] == "s8a_blocked" and p["blocking_error"]
    with Session(engine) as db:
        row = db.get_one(S8CheckReceipt, p["s8a_receipt_id"])
        assert (
            row.cache_reused
            and row.check_summary_json["generic_receipt_id"] == good["s8a_receipt_id"]
        )
        snapshot(
            "cached-invalid-enterprise",
            result,
            cache_reused=row.cache_reused,
            generic_receipt_id=row.check_summary_json["generic_receipt_id"],
        )
