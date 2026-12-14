"""Frozen arm evidence must agree with the manifest before a pair earns coverage."""

import pytest
from gate_fixtures import GateBatch
from skill_fixtures import DEFAULT, MR
from sqlalchemy.orm import Session

from bwd.kernel.models import Skill

BWD = {"case_source_id": "bwd-kb"}
WIKI = {"case_source_id": "corp-wiki", "wiki_page_id": "one", "version": "r1"}


@pytest.fixture
def batch(engine, storage, tmp_path, monkeypatch):
    with Session(engine) as db, db.begin():
        db.get_one(Skill, DEFAULT).supported_entry_scenarios = [MR]
    return GateBatch(engine, storage, tmp_path, monkeypatch)


@pytest.mark.parametrize(
    "arm,source,frozen",
    [
        ("candidate", {"snapshot_id": "base"}, "next"),
        ("baseline", {"snapshot_id": "next"}, "next"),
        ("candidate", {}, "next"),
        ("candidate", {"snapshot_id": "  "}, "next"),
        ("candidate", {"snapshot_id": "unexpected"}, None),
    ],
)
def test_mismatch_excludes_pair_and_candidate_coverage(batch, arm, source, frozen):
    batch.add(batch.sample)
    batch.start(baseline_snapshot_id="base", candidate_snapshot_id=frozen)
    assert batch.report().gate_status == "PASS"
    run = batch.get(arm)
    batch.change(arm, actual_case_sources=(*run.actual_case_sources, BWD | source))
    report = batch.report()
    gate = report.gate_report_json
    assert report.gate_status == "INCONCLUSIVE"
    assert any(
        r["ref"] == run.run_uuid
        and r["status"] == "INCONCLUSIVE"
        and r["code"] in ("VERSION_MISMATCH", "KB_SNAPSHOT_MISMATCH")
        for r in gate["gate_reasons"]
    )
    assert gate["effective_pairs"] == 0
    assert gate["tier_breakdown"]["entry_pass_counts"] == {MR: 0}
    assert all(r.eval_verdict != "pass" for r in report.runs if r.arm in (arm, "candidate"))
    assert batch.domain.run_status(run.run_uuid).eval_verdict == "inconclusive"


def test_unqueried_wiki_and_live_revision_drift(batch):
    batch.add(batch.sample)
    batch.start(baseline_snapshot_id="base", candidate_snapshot_id="next")
    for sources in ((), (WIKI,)):
        for arm in ("baseline", "candidate"):
            batch.change(arm, actual_case_sources=sources)
        assert batch.report().gate_status == "PASS"
    batch.change(actual_case_sources=(WIKI | {"version": "r2"},))
    assert batch.report().gate_status == "PENDING_REVIEW"


def test_generic_violation_takes_precedence_over_mismatch(batch):
    batch.add(batch.sample, product_id="shared", sample_tier="generic")
    batch.start(baseline_snapshot_id="base", candidate_snapshot_id="next")
    assert batch.report().gate_status == "PASS"
    batch.change(actual_case_sources=(WIKI, BWD | {"snapshot_id": "base"}))
    report = batch.report()
    assert report.gate_status == "BLOCK"
    assert "GENERIC_KB_SCOPE" in {r["code"] for r in report.gate_report_json["gate_reasons"]}
    assert report.gate_report_json["tier_breakdown"]["entry_pass_counts"] == {MR: 0}


@pytest.mark.parametrize("arm", ["candidate", "baseline"])
@pytest.mark.parametrize("source", [BWD, BWD | {"snapshot_id": None}], ids=["omitted", "null"])
def test_rework1_unfrozen_arm_rejects_any_bwd_source(batch, arm, source):
    batch.add(batch.sample)
    batch.start(baseline_snapshot_id=None, candidate_snapshot_id=None)
    assert batch.report().gate_status == "PASS"
    run = batch.get(arm)
    batch.change(arm, actual_case_sources=(source,))
    report = batch.report()
    gate = report.gate_report_json
    assert report.gate_status == "INCONCLUSIVE"
    assert any(
        r["code"] == "KB_SNAPSHOT_MISMATCH"
        and r["ref"] == run.run_uuid
        and r["status"] == "INCONCLUSIVE"
        for r in gate["gate_reasons"]
    )
    assert gate["effective_pairs"] == 0
    assert gate["tier_breakdown"]["entry_pass_counts"] == {MR: 0}
    assert all(r.eval_verdict != "pass" for r in report.runs if r.arm in (arm, "candidate"))
    assert batch.domain.run_status(run.run_uuid).eval_verdict == "inconclusive"
