import json
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from workbench_fixtures import API, MONDAY, REVIEW, WEEK, card, pattern, task

from bwd.domains.workbench import facade
from bwd.kernel.errors import ConflictError
from bwd.kernel.models import EvalFakeFixFinding, ImprovementProposal, KbSnapshot, ProblemPattern
from bwd.kernel.models.release import Release


def finding(db, key, source="healing_task"):
    db.add(
        EvalFakeFixFinding(
            finding_id="finding-" + key,
            source_type=source,
            source_ref_id=key,
            rule_version="1",
            rule_code="WEAKENED_TESTS",
            state="rule_triggered",
            evidence_digest="a" * 64,
            evidence_excerpt="Existing assertion removed",
        )
    )


@pytest.mark.parametrize(
    "handoff_tag",
    [None, "POLICY_EXPECTED_HANDOFF", "STD_FLOW_TO_ADVISED"],
    ids=["none", "policy", "verdict"],
)
def test_single_safety_requires_confirmed_production_finding(
    board, engine, agent, monkeypatch, handoff_tag
):
    tags = [handoff_tag] if handoff_tag else []
    final = "skip" if handoff_tag else "failed"
    original = agent.run_structured_task

    def classify(kind, prompt, *args):
        result = original(kind, prompt, *args)
        if (
            kind == "attribution"
            and "STD_FLOW_TO_ADVISED" in json.loads(prompt)["task"]["signal_tags"]
        ):
            result["disposition_verdict"] = "valid_handoff"
        return result

    monkeypatch.setattr(agent, "run_structured_task", classify)
    with Session(engine) as db, db.begin():
        for k in ("raw", "waive", "confirm", "eval"):
            task(db, k, fp=k, tags=[*tags, "FAKE_FIX_RULE_TRIGGERED"], final=final)
        for k in ("waive", "confirm", "eval"):
            finding(db, k, source="eval_run" if k == "eval" else "healing_task")
        task(db, "manifest", fp="missing manifest", tags=[*tags, "MANIFEST_ERROR"], final=final)
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        initial = set(db.scalars(select(ProblemPattern.representative_fingerprint)))
        for k in ("confirm", "waive", "eval"):
            row = db.get_one(EvalFakeFixFinding, "finding-" + k)
            row.state = "false_positive_waived" if k == "waive" else "confirmed_violation"
            row.reviewed_by, row.reviewed_at = "reviewer", MONDAY
            if k == "waive":
                row.waiver_reason = "人工核对原始断言"
    for _ in range(2):
        board.run_week(WEEK)
    with Session(engine) as db:
        patterns = {p.pattern_id: p.occurrences_4w for p in db.scalars(select(ProblemPattern))}
        owners = {card(db, k).pattern_id for k in ("confirm", "manifest")}
        assert None not in owners and len(owners) == 2 and patterns == dict.fromkeys(owners, 1)
        assert initial == {"missing manifest"}
        assert all(card(db, k).pattern_id is None for k in ("raw", "waive", "eval"))
    # Previously assigned safety incidents retain their signal family beyond the four-week window.
    with Session(engine) as db, db.begin():
        for fp in ("confirm", "missing manifest"):
            task(db, "ordinary-" + fp, fp=fp, tags=["UNRESOLVED"], days=28)
    board.run_week("2026-W52")
    with Session(engine) as db:
        assert all(
            card(db, "ordinary-" + fp).pattern_id is None for fp in ("confirm", "missing manifest")
        )


def test_priority_formula_tie_break_and_soft_merge(board, engine, http):
    with Session(engine) as db, db.begin():
        for k, tags in [("safety", ["MANIFEST_ERROR"]), ("a", []), ("b", [])]:
            pattern(db, "PAT-" + k, fp=k)
            task(db, k, fp=k, tags=tags)
    board.run_week(WEEK)
    route = API + "/patterns"
    rows = http.get(route).json()
    assert [(p["pattern_id"], p["priority_score"]) for p in rows] == [
        ("PAT-safety", 3),
        ("PAT-a", 2),
        ("PAT-b", 2),
    ]
    merged = {"source_pattern_id": "PAT-b", "target_pattern_id": "PAT-a"}
    assert http.post(route + "/merge", json=merged).status_code == 403
    assert http.post(route + "/merge", headers=REVIEW, json=merged).status_code == 200
    top = http.get(API + "/overview/weekly").json()["top_patterns"]
    assert [p["pattern_id"] for p in top] == ["PAT-a", "PAT-safety"]
    assert top[0]["occurrences_4w"] == 2 and top[0]["priority_score"] == 4


def test_patch_reviewer_and_allowed_manual_transitions(engine, http):
    with Session(engine) as db, db.begin():
        for state in ("emerging", "persistent", "rising", "not_improved", "regressed"):
            pattern(db, state, status=state)
    for state in ("emerging", "persistent", "rising", "not_improved", "regressed"):
        url = f"{API}/patterns/{state}"
        assert http.patch(url, json={"status": "proposed"}).status_code == 403
        assert http.patch(url, headers=REVIEW, json={"status": "proposed"}).status_code == 200
        for invalid in ("released_observing", "resolved", "regressed", "not_improved"):
            assert http.patch(url, headers=REVIEW, json={"status": invalid}).status_code == 409
        assert http.patch(url, headers=REVIEW, json={"status": "persistent"}).status_code == 200
        assert http.patch(url, headers=REVIEW, json={"status": "ignored"}).status_code == 200


@pytest.mark.parametrize("order", [(1, 1, 2), (2, 1, 1)], ids=["in-order", "late-R1"])
def test_real_release_and_stale_rollback(engine, order):
    with Session(engine) as db, db.begin():
        pattern(db, "P", status="proposed")
        db.add(
            KbSnapshot(
                snapshot_id="S",
                repo_commits_digest="abcd",
                repo_commits={},
                shared_commit_sha="a" * 40,
                snapshot_type="released",
                build_status="ready",
            )
        )
        db.flush()
        for n in (1, 2):
            db.add(
                ImprovementProposal(
                    proposal_id=f"p{n}",
                    week_key=f"2026-W4{n}",
                    pattern_id="P",
                    title="proposal",
                    improvement_layer="generic_skill",
                    git_diff_text="diff",
                    status="s8b_verified",
                    risk_level="low",
                )
            )
            db.add(
                Release(
                    skill_id="ci-self-healing",
                    release_id=f"R{n}",
                    release_kind="standard",
                    target_snapshot_id="S",
                    created_by="reviewer",
                    status="completed",
                    proposal_ids=[f"p{n}"],
                    activated_at=MONDAY + timedelta(days=n),
                )
            )

    def mark(n, **kwargs):
        facade.mark_released(
            f"R{n}", [f"p{n}"], MONDAY + timedelta(days=n), engine=engine, **kwargs
        )

    def revert(n):
        facade.revert_released(f"R{n}", [f"p{n}"], "approved", engine=engine)

    with pytest.raises(ConflictError):
        facade.mark_released("missing", ["p1"], MONDAY, engine=engine)
    with pytest.raises(ConflictError):
        facade.mark_released("R1", ["p2"], MONDAY + timedelta(days=1), engine=engine)
    for n in order:
        mark(n)
    with Session(engine) as db:
        assert [db.get_one(ImprovementProposal, key).status for key in ("p1", "p2")] == [
            "released",
            "released",
        ]
        row = db.get_one(ProblemPattern, "P")
        assert (row.linked_release_id, row.observation_started_at) == (
            "R2",
            MONDAY + timedelta(days=2),
        )
    revert(1)
    revert(1)
    with Session(engine) as db:
        row = db.get_one(ProblemPattern, "P")
        assert (row.status, row.linked_release_id, row.observation_started_at) == (
            "released_observing",
            "R2",
            MONDAY + timedelta(days=2),
        )
        assert db.get_one(ImprovementProposal, "p2").status == "released"
    revert(2)
    revert(2)
    with Session(engine) as db:
        row = db.get_one(ProblemPattern, "P")
        assert row.status == "proposed" and row.observation_started_at is None
        assert row.linked_release_id is None
        assert db.get_one(ImprovementProposal, "p2").status == "approved"


def test_release_observation_share_drop_flat_and_rebound(board, engine):
    with Session(engine) as db, db.begin():
        for key in ("fall", "flat"):
            row = pattern(db, key, fp=key, status="released_observing")
            row.linked_release_id, row.observation_started_at = "R", MONDAY
        for day in (-7, 0, 7):
            for key in ("flat", "fall" if day < 0 else "other"):
                task(db, f"{key}{day}", fp=key, days=day)
    board.run_week("2026-W47")
    board.run_week(WEEK)
    with Session(engine) as db:
        assert db.get_one(ProblemPattern, "fall").status == "released_observing"
    board.run_week("2026-W49")
    with Session(engine) as db, db.begin():
        assert db.get_one(ProblemPattern, "fall").status == "resolved"
        assert db.get_one(ProblemPattern, "flat").status == "not_improved"
        for k in range(4):
            task(db, f"rebound-{k}", fp="fall", days=14)
    board.run_week("2026-W50")
    with Session(engine) as db:
        assert db.get_one(ProblemPattern, "fall").status == "regressed"
        assert db.get_one(ProblemPattern, "flat").status == "not_improved"


def test_historical_catchup_observes_drop_before_later_rebound(board, engine):
    with Session(engine) as db, db.begin():
        p = pattern(db, "case", status="released_observing")
        p.linked_release_id, p.observation_started_at = "R", MONDAY
        for day, fp in [(-6, "compiler incompatible"), (1, "different"), (8, "different")]:
            task(db, f"task-{day}", fp=fp, days=day)
        for i in range(10):
            task(db, f"rebound-{i}", days=14)
    # The first execution after release catches up three weeks in one transaction.
    for _ in range(2):
        board.run_week("2026-W50")
        with Session(engine) as db:
            assert db.get_one(ProblemPattern, "case").status == "regressed"


def test_rejected_and_blocked_proposals_return_only_the_current_pattern(board, engine):
    from bwd.kernel.models import EvalBatchManifest, S8CheckReceipt

    with Session(engine) as db, db.begin():
        for key in ("rejected", "pending", "gate"):
            pattern(db, key, status="proposed")
        db.flush()
        for key, state, week in [
            ("rejected", "rejected", 48),
            ("pending", "rejected", 47),
            ("pending", "pending_review", 48),
            ("gate", "s8b_verified", 48),
        ]:
            db.add(
                ImprovementProposal(
                    proposal_id=f"{key}-{week}",
                    week_key=f"2026-W{week}",
                    pattern_id=key,
                    title=key,
                    improvement_layer="generic_skill",
                    risk_level="low",
                    status=state,
                    git_diff_text="diff",
                )
            )
        db.add(
            S8CheckReceipt(
                receipt_id="receipt",
                stage="s8b",
                proposal_or_bundle_id="bundle",
                verified_baseline_json={},
                generic_skill_sha256="a" * 64,
                catalog_exit_code=0,
                check_summary_json={"proposal_ids": ["gate-48"]},
            )
        )
        db.add(
            EvalBatchManifest(
                batch_run_id="batch",
                dataset_version="v",
                dataset_manifest_sha256="d" * 64,
                optimization_goal="effectiveness",
                baseline_skill_ref={},
                candidate_skill_ref={},
                gate_rule_version="1",
                s8b_receipt_id="receipt",
                s8b_passed=True,
                tag_query_rules=[],
                frozen_samples=[],
                paired_runs=1,
                total_executions=2,
                estimated_container_hours=1,
                available_concurrency=1,
                estimated_p95_minutes=60,
                gate_status="BLOCK",
            )
        )
    board.run_week(WEEK)
    with Session(engine) as db:
        assert {p.pattern_id: p.status for p in db.scalars(select(ProblemPattern))} == {
            "rejected": "persistent",
            "gate": "persistent",
            "pending": "proposed",
        }


def test_priority_multiplies_improvability_by_weekly_trend(board, engine):
    with Session(engine) as db, db.begin():
        pattern(db, "up", fp="up").improvement_layer = "bwd_knowledge"
        pattern(db, "down", fp="down")
        for key, offsets in [("up", [-7, 0, 1]), ("down", [-7, -6, 0])]:
            for n, days in enumerate(offsets):
                task(db, f"{key}{n}", fp=key, days=days)
    board.run_week(WEEK)
    with Session(engine) as db:
        up, down = db.get_one(ProblemPattern, "up"), db.get_one(ProblemPattern, "down")
        assert up.occurrences_4w == down.occurrences_4w == 3
        assert up.priority_score == pytest.approx(3 * 2 * 0.8 * 1.25)
        assert down.priority_score == 3 * 2 * 1.0 * 0.75


def test_merge_without_prior_card_preserves_both_representatives(board, engine, http):
    with Session(engine) as db, db.begin():
        pattern(db, "A", fp="source")
        pattern(db, "B", fp="survivor")
    assert http.post(
        API + "/patterns/merge",
        json={"source_pattern_id": "A", "target_pattern_id": "B"},
        headers=REVIEW,
    ).is_success
    with Session(engine) as db, db.begin():
        task(db, "first", fp="source")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        task(db, "second", fp="survivor")
        task(db, "new-context", fp="source", tags=["UNRESOLVED"])
    board.run_week(WEEK)
    with Session(engine) as db:
        assert card(db, "second").pattern_id == "B"
        assert card(db, "new-context").pattern_id is None
