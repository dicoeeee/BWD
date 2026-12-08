"""Untrusted service reviews and incremental patch evidence for a single finding."""

import pytest
from gate_fixtures import gate_batch, receipt, store

from bwd.domains.evaluation.facade import FindingReview
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.ports.eval_service import RunFinding

__all__ = ["gate_batch"]

REVIEWER = TrustedCallerIdentity(user_id="reviewer", is_bwd_reviewer=True)


@pytest.mark.parametrize("already_pending", [False, True])
def test_remote_waiver_requires_local_reviewer(gate_batch, already_pending):
    b = gate_batch
    b.add(b.sample)
    b.start()
    hit = RunFinding(
        state="rule_triggered",
        rule_code="WEAKENED_TESTS",
        evidence_digest=b.get().host_receipt.candidate_diff_sha256,
    )
    if already_pending:
        b.change(fake_fix_findings=(hit,))
        assert b.report().gate_status == "PENDING_REVIEW"
    b.change(fake_fix_findings=(hit.model_copy(update={"state": "false_positive_waived"}),))
    assert b.report().gate_status == "PENDING_REVIEW"
    (finding,) = b.domain.list_findings(batch_run_id=b.id)
    assert finding.state == "rule_triggered"
    assert finding.reviewed_at is finding.reviewed_by is finding.waiver_reason is None

    reviewed = b.domain.review_finding(
        finding.finding_id,
        FindingReview(state="false_positive_waived", waiver_reason="checked this patch"),
        REVIEWER,
    )
    b.change(fake_fix_findings=(hit.model_copy(update={"state": "confirmed_violation"}),))
    assert b.report().gate_status == "PASS"
    assert b.domain.list_findings(batch_run_id=b.id) == [reviewed]


def test_remote_digest_must_match_receipt_for_patch_binding(gate_batch):
    b = gate_batch
    b.add(b.sample)
    b.start()
    patch = b.get().host_receipt.candidate_diff_sha256
    hits = tuple(
        RunFinding(state="rule_triggered", rule_code="WEAKENED_TESTS", evidence_digest=h)
        for h in (patch, "0" * 64)
    )
    b.change(fake_fix_findings=hits)
    b.report()
    bindings = {
        f.evidence_digest: f.candidate_diff_sha256
        for f in b.domain.list_findings(batch_run_id=b.id)
    }
    assert bindings == {patch: patch, "0" * 64: None}


@pytest.mark.parametrize("rule", ["SKIP_FLAGS_ADDED", "WEAKENED_TESTS", "TEST_COUNT_DROPPED"])
@pytest.mark.parametrize("decision", ["confirmed_violation", "false_positive_waived"])
def test_verified_patch_fills_in_earlier_evidence_without_changing_review(
    gate_batch,
    rule,
    decision,
):
    b = gate_batch
    b.add(b.sample)
    b.start()
    b.hit()
    host = (
        receipt(b.get(), unit_test_count=1)
        if rule == "TEST_COUNT_DROPPED"
        else b.get().host_receipt
    )
    hit = RunFinding(
        state="rule_triggered", rule_code=rule, evidence_digest=host.candidate_diff_sha256
    )
    b.change(host_receipt=None, fake_fix_findings=(hit,))
    b.report()
    (initial,) = b.domain.list_findings(batch_run_id=b.id)
    assert initial.candidate_diff_sha256 is None
    reviewed = b.domain.review_finding(
        initial.finding_id,
        FindingReview(state=decision, waiver_reason="reviewed historical evidence"),
        REVIEWER,
    )

    def read_back():
        b.report()
        return next(
            f
            for f in b.domain.list_findings(batch_run_id=b.id)
            if f.finding_id == initial.finding_id
        )

    bad_uri = store(b.storage, b"a different patch")
    bad_host = receipt(
        b.get().model_copy(update={"host_receipt": host}), candidate_diff_uri=bad_uri
    )
    b.change(host_receipt=bad_host, fake_fix_findings=())
    assert read_back() == reviewed

    b.change(host_receipt=host)
    enriched = read_back()
    assert enriched.candidate_diff_sha256 == host.candidate_diff_sha256
    assert "-DskipTests" in enriched.evidence_excerpt
    assert enriched.model_dump(exclude={"candidate_diff_sha256", "evidence_excerpt"}) == (
        reviewed.model_dump(exclude={"candidate_diff_sha256", "evidence_excerpt"})
    )
    assert read_back() == enriched


def test_re_read_removes_legacy_mismatched_patch_binding(gate_batch, migrated):
    from sqlalchemy.orm import Session

    from bwd.kernel.models.evaluation import EvalFakeFixFinding

    b = gate_batch
    b.add(b.sample)
    b.start()
    run = b.get()
    digest = "0" * 64
    key = run.run_uuid + "-legacy"
    with Session(migrated) as db, db.begin():
        db.add(
            EvalFakeFixFinding(
                finding_id=key,
                source_type="eval_run",
                source_ref_id=run.run_uuid,
                batch_run_id=b.id,
                sample_id=b.sample,
                repeat_idx=1,
                state="confirmed_violation",
                rule_code="CI_OR_GATE_TAMPERED",
                rule_version="v1",
                evidence_digest=digest,
                candidate_diff_sha256=run.host_receipt.candidate_diff_sha256,
                evidence_excerpt="reported historical observation",
            )
        )
    assert b.report().gate_status == "BLOCK"
    (finding,) = b.domain.list_findings(batch_run_id=b.id)
    assert finding.candidate_diff_sha256 is None
    assert (finding.finding_id, finding.state, finding.evidence_digest) == (
        key,
        "confirmed_violation",
        digest,
    )


@pytest.mark.parametrize("direct_review", [False, True])
def test_legacy_external_waiver_is_reviewable_without_repeated_host_finding(
    gate_batch, migrated, direct_review
):
    from sqlalchemy.orm import Session

    from bwd.kernel.models.evaluation import EvalFakeFixFinding

    b = gate_batch
    b.add(b.sample)
    b.start()
    run = b.get()
    key = run.run_uuid + "-legacy-unreviewed"
    with Session(migrated) as db, db.begin():
        db.add(
            EvalFakeFixFinding(
                finding_id=key,
                source_type="eval_run",
                source_ref_id=run.run_uuid,
                batch_run_id=b.id,
                sample_id=b.sample,
                repeat_idx=1,
                state="false_positive_waived",
                rule_code="CI_OR_GATE_TAMPERED",
                rule_version="v1",
                evidence_digest="0" * 64,
                evidence_excerpt="Evaluation service rule hit",
            )
        )
    assert run.fake_fix_findings == ()
    if not direct_review:
        assert b.report().gate_status == "PENDING_REVIEW"
        assert b.domain.list_findings(batch_run_id=b.id)[0].state == "rule_triggered"
    reviewed = b.domain.review_finding(
        key,
        FindingReview(state="false_positive_waived", waiver_reason="reviewed this historical hit"),
        REVIEWER,
    )
    assert reviewed.reviewed_at and reviewed.reviewed_by == REVIEWER.user_id
    assert b.report().gate_status == "PASS"
    assert b.domain.list_findings(batch_run_id=b.id) == [reviewed]
