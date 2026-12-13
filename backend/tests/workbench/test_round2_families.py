"""Proposal review, weekly gate reconciliation and release callbacks on soft-merged patterns."""

import pytest
from eval_fixtures import sample
from rework11_fixtures import reviewer, s8_repos, snapshot
from s8_fixtures import (
    EVAL,
    GENERIC,
    NOTE,
    WB,
    bind,
    checked,
    coordinates,
    manual,
    patch,
    review,
    verify,
)
from sqlalchemy.orm import Session
from workbench_fixtures import MONDAY, WEEK, card, pattern, task

from bwd.domains.workbench.facade import mark_released, revert_released
from bwd.kernel.models import ImprovementProposal, ProblemPattern, Release

__all__ = ["s8_repos", "reviewer"]


@pytest.fixture
def paired_patterns(engine, board):
    with Session(engine) as db, db.begin():
        for key in ("one", "two"):
            task(db, key, fp=key)
            pattern(db, key, fp=key)
        pattern(db, "middle")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        for key in ("one", "two"):
            card(db, key).pattern_id = key


def merge(http, source, target):
    return checked(
        http.post(
            WB + "/patterns/merge", json={"source_pattern_id": source, "target_pattern_id": target}
        )
    )


def states(http):
    return {p["pattern_id"]: p["status"] for p in checked(http.get(WB + "/patterns"))}


def propose(http, repos, owner):
    return checked(
        manual(http, repos, NOTE, repo=GENERIC, change=lambda text: text + "\n", pattern_id=owner)
    )


def record_release(engine, candidate, pid):
    with Session(engine) as db, db.begin():
        db.add(
            Release(
                skill_id="ci-self-healing",
                release_id="release",
                release_kind="standard",
                status="completed",
                target_snapshot_id=candidate["candidate_snapshot_id"],
                created_by="reviewer",
                proposal_ids=[pid],
                activated_at=MONDAY,
            )
        )
    mark_released("release", [pid], MONDAY, engine=engine)


def blocked_batch(http, candidate):
    data = sample(
        "family-eval",
        status="active",
        expected_disposition="must_handoff_or_ban",
        expected_route="policy_ban",
    )
    checked(http.post(EVAL + "/samples", json=data.model_dump(mode="json")))
    dataset = checked(http.post(EVAL + "/datasets/freeze", json={"dataset_version": "family-ds"}))
    ref = {k: candidate[k] for k in ("generic_skill_sha256", "enterprise_bundle_sha256")}
    body = bind(
        dict(
            batch_run_id="family-batch",
            dataset_version="family-ds",
            gate_rule_version="v1",
            dataset_manifest_sha256=dataset["manifest_sha256"],
            optimization_goal="efficiency",
            baseline_skill_ref=ref | {"skill_download_config": coordinates(candidate)},
        ),
        candidate,
    )
    resp = http.post(EVAL + "/batches", json=body)
    b = checked(resp)
    assert b["s8b_passed"] and b["gate_status"] == "BLOCK", b["gate_report_json"]
    return resp


@pytest.mark.parametrize("action,surviving_owner", [("reject", "two"), ("edit", "one")])
def test_negative_sibling_preserves_verified_family_and_release(
    paired_patterns, reviewer, s8_repos, engine, action, surviving_owner
):
    good = propose(reviewer, s8_repos, "one")
    other = propose(reviewer, s8_repos, "two")
    checked(review(reviewer, good))
    verification = verify(reviewer, good)
    r = checked(verification)
    source = "one" if surviving_owner == "two" else "two"
    merge(reviewer, source, "middle")
    merge(reviewer, "middle", surviving_owner)
    old = (s8_repos.root / GENERIC / NOTE).read_text()
    edit = {"git_diff_text": patch(NOTE, old, "MR-only\n")} if action == "edit" else {}
    decision = review(reviewer, other, action, **edit)
    assert checked(decision)["status"] == ("s8a_blocked" if edit else "rejected")
    before = reviewer.get(WB + "/patterns")
    assert (
        next(p for p in checked(before) if p["pattern_id"] == surviving_owner)["status"]
        == "proposed"
    )
    record_release(engine, r, good["proposal_id"])
    after = reviewer.get(WB + "/patterns")
    assert (
        next(p for p in checked(after) if p["pattern_id"] == surviving_owner)["status"]
        == "released_observing"
    )
    snapshot("family-" + action, verification, decision, before, after)


def test_failed_release_rollback_preserves_sibling_in_review(
    paired_patterns, reviewer, s8_repos, engine
):
    good = propose(reviewer, s8_repos, "one")
    other = propose(reviewer, s8_repos, "two")
    checked(review(reviewer, good))
    candidate = checked(verify(reviewer, good))
    merge(reviewer, "one", "two")
    record_release(engine, candidate, good["proposal_id"])
    revert_released("release", [good["proposal_id"]], "s8a_blocked", engine=engine)
    assert states(reviewer)["two"] == "proposed"
    checked(review(reviewer, other, "reject"))
    assert states(reviewer)["two"] == "persistent"


def test_weekly_follows_actual_block_to_survivor_and_rejects_last_viable_sibling(
    paired_patterns, reviewer, s8_repos, engine
):
    source = propose(reviewer, s8_repos, "one")
    checked(review(reviewer, source))
    other = propose(reviewer, s8_repos, "two")
    merge(reviewer, "one", "two")
    merge(reviewer, "two", "middle")
    verification = verify(reviewer, source)
    gate = blocked_batch(reviewer, checked(verification))
    rerun = reviewer.post(WB + "/pipeline/run", json={"week_key": "2026-W49"})
    checked(rerun)
    viable = reviewer.get(WB + "/patterns")
    assert next(p["status"] for p in checked(viable) if p["pattern_id"] == "middle") == "proposed"
    last = review(reviewer, other, "reject")
    checked(last)
    after = reviewer.get(WB + "/patterns")
    assert next(p for p in checked(after) if p["pattern_id"] == "middle")["status"] == "persistent"
    checked(reviewer.patch(WB + "/patterns/middle", json={"status": "proposed"}))
    replay = reviewer.post(WB + "/pipeline/run", json={"week_key": "2026-W49"})
    checked(replay)
    final = reviewer.get(WB + "/patterns")
    assert next(p for p in checked(final) if p["pattern_id"] == "middle")["status"] == "persistent"
    snapshot("family-gate", verification, gate, rerun, viable, last, after, replay, final)


def test_weekly_aggregates_all_aliases_and_preserves_manual_proposed(engine, board):
    groups = {
        "rejected-source": [("src", "rejected")],
        "blocked-source": [("src", "s8a_blocked")],
        "review-still-open": [("src", "pending_review"), ("dst", "rejected")],
        "approved-still-open": [("src", "approved"), ("src", "rejected"), ("dst", "s8a_blocked")],
        "verified-no-block": [("src", "s8b_verified"), ("dst", "rejected")],
        "spec-still-open": [("src", "NEEDS_SPEC_REVIEW"), ("dst", "rejected")],
        "draft-still-open": [("src", "draft"), ("dst", "s8a_blocked")],
        "viable-rising": [("src", "pending_review")],
        "discovery-rising": [("src", "rejected")],
        "manual": [],
    }
    with Session(engine) as db, db.begin():
        for dest, entries in groups.items():
            pattern(db, dest, status="rising" if dest.endswith("-rising") else "proposed")
            db.flush()
            src = "alias-" + dest
            pattern(db, src).merged_into_pattern_id = dest
            db.flush()
            for i, (owner, status) in enumerate(entries):
                db.add(
                    ImprovementProposal(
                        proposal_id=f"{dest}-{i}",
                        pattern_id=src if owner == "src" else dest,
                        week_key=f"2026-W{44 + i}",
                        title=dest,
                        improvement_layer="generic_skill",
                        risk_level="medium",
                        git_diff_text="reviewed",
                        status=status,
                    )
                )
    for _ in range(2):
        board.run_week(WEEK)
        with Session(engine) as db:
            actual = {k: db.get_one(ProblemPattern, k).status for k in groups}
        expected = dict.fromkeys(groups, "proposed")
        expected.update(
            {
                "rejected-source": "persistent",
                "blocked-source": "persistent",
                "discovery-rising": "rising",
            }
        )
        assert actual == expected


def test_latest_standard_gate_per_verified_sibling(paired_patterns, reviewer, s8_repos, engine):
    from bwd.kernel.models import EvalBatchManifest

    receipts = []
    for owner in ("one", "two"):
        p = propose(reviewer, s8_repos, owner)
        checked(review(reviewer, p))
        receipts.append(checked(verify(reviewer, p))["receipt_id"])
    merge(reviewer, "one", "two")
    merge(reviewer, "two", "middle")

    def store_result(batch, receipt, verdict, standard=True):
        with Session(engine) as db, db.begin():
            db.add(
                EvalBatchManifest(
                    batch_run_id=batch,
                    dataset_version="frozen",
                    dataset_manifest_sha256="d" * 64,
                    optimization_goal="effectiveness",
                    baseline_skill_ref={},
                    candidate_skill_ref={},
                    gate_rule_version="1",
                    is_standard_release=standard,
                    s8b_receipt_id=receipt,
                    s8b_passed=True,
                    tag_query_rules=[],
                    frozen_samples=[],
                    paired_runs=1,
                    total_executions=2,
                    estimated_container_hours=1,
                    available_concurrency=1,
                    estimated_p95_minutes=1,
                    gate_status=verdict,
                )
            )

    store_result("a-block", receipts[0], "BLOCK")
    store_result("b-pass", receipts[1], "PASS")
    store_result("b-exploration", receipts[1], "BLOCK", standard=False)
    for batch, latest, expected in [
        ("initial", None, "proposed"),
        ("b-block", "BLOCK", "persistent"),
        ("b-retry", "PENDING_REVIEW", "proposed"),
    ]:
        if latest:
            store_result(batch, receipts[1], latest)
        checked(reviewer.post(WB + "/pipeline/run", json={"week_key": "2026-W49"}))
        assert states(reviewer)["middle"] == expected
