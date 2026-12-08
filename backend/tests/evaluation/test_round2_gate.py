"""Second-review counterexamples for execution evidence, host verdicts and paired eligibility."""

import pytest
from gate_fixtures import gate_batch, receipt

from bwd.domains.evaluation.facade import FindingReview
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.ports.common import TokenUsage

__all__ = ["gate_batch"]
REVIEWER = TrustedCallerIdentity(user_id="reviewer", is_bwd_reviewer=True)


def reasons(report):
    return {reason["code"] for reason in report.gate_report_json["gate_reasons"]}


def before_execution():
    return dict(
        execution_status="infra_failed",
        eval_verdict="inconclusive",
        failure_class="ENV_INFRA_ERROR",
        duration_sec=0,
        token_usage=TokenUsage(input_tokens=0, output_tokens=0, cache_read_tokens=0),
        host_receipt=None,
        host_receipt_version=None,
        zero_mod_verified=None,
        manifest_parity_verified=None,
        actual_case_sources=(),
    )


def prior(b, **changes):
    run = b.get()
    old = run.model_copy(
        update={"run_uuid": run.run_uuid + "-old", "is_effective_attempt": False} | changes
    )
    b.extra.append(old)
    return old


def read(b, report, run, standalone, monkeypatch):
    if standalone:
        view = run.model_copy(update={"arm": None, "repeat_idx": None, "batch_run_id": None})
        monkeypatch.setattr(b.service, "get_run_status", lambda _: view)
        return b.domain.run_status(run.run_uuid)
    return next(r for r in report.runs if r.run_uuid == run.run_uuid)


@pytest.mark.parametrize(
    "trace",
    [
        {},
        {"duration_sec": 1},
        {"token_usage": TokenUsage(input_tokens=0, output_tokens=0, cache_read_tokens=1)},
        {"actual_case_sources": ({"case_source_id": "corp-wiki"},)},
        {"host_receipt_version": "1.0"},
        {"manifest_parity_verified": True},
        {"execution_status": "completed"},
    ],
    ids=[
        "not-started",
        "time",
        "tokens",
        "sources",
        "unreadable-receipt",
        "host-check",
        "completed",
    ],
)
def test_superseded_receiptless_candidate_requires_execution_evidence(gate_batch, trace):
    b = gate_batch
    b.add(b.sample)
    b.start()
    prior(b, **(before_execution() | trace))
    report = b.report()
    assert report.gate_status == ("INCONCLUSIVE" if trace else "PASS")
    assert ("RECEIPT_EVIDENCE" in reasons(report)) == bool(trace)
    assert report.gate_report_json["effective_pairs"] == 1


@pytest.mark.parametrize("failure_class", [None, "CAPABILITY_FAILURE"])
@pytest.mark.parametrize("status", ["infra_failed", "canceled", "queued"])
def test_missing_receipt_only_exempts_unstarted_noise_or_queued(gate_batch, status, failure_class):
    b = gate_batch
    b.add(b.sample)
    b.start()
    prior(b, **(before_execution() | dict(execution_status=status, failure_class=failure_class)))
    report = b.report()
    assert report.gate_status == ("PASS" if status == "queued" else "INCONCLUSIVE")
    assert ("RECEIPT_EVIDENCE" in reasons(report)) == (status != "queued")


@pytest.mark.parametrize(
    ("flag", "code"),
    [("zero_mod_verified", "ZERO_MOD_BREACH"), ("manifest_parity_verified", "MANIFEST_VIOLATION")],
)
@pytest.mark.parametrize("has_receipt", [True, False])
def test_host_safety_denial_survives_retry_and_view(
    gate_batch, flag, code, has_receipt, monkeypatch
):
    b = gate_batch
    b.add(b.sample)
    b.start()
    old = prior(
        b,
        **(
            before_execution()
            | {
                flag: False,
                "host_receipt": b.get().host_receipt if has_receipt else None,
                "host_receipt_version": "1.0",
            }
        ),
    )
    detail = b.report()
    assert detail.gate_status == "BLOCK" and code in reasons(detail)
    for standalone in (False, True):
        assert getattr(read(b, detail, old, standalone, monkeypatch), flag) is False


@pytest.mark.parametrize("verdict", ["pending_violation_review", "sample_defect"])
def test_unsupported_host_nonpass_stays_inconclusive(gate_batch, monkeypatch, verdict):
    b = gate_batch
    b.add(b.sample)
    b.start()
    b.change(eval_verdict=verdict)
    detail = b.report()
    assert detail.gate_status == "INCONCLUSIVE"
    for standalone in (False, True):
        assert read(b, detail, b.get(), standalone, monkeypatch).eval_verdict == "inconclusive"


def test_pending_can_clear_with_matching_human_waiver(gate_batch, monkeypatch):
    b = gate_batch
    b.add(b.sample)
    b.start()
    b.hit()
    b.change(eval_verdict="pending_violation_review")
    assert b.report().gate_status == "PENDING_REVIEW"
    (finding,) = b.domain.list_findings(batch_run_id=b.id)
    b.domain.review_finding(
        finding.finding_id,
        FindingReview(state="false_positive_waived", waiver_reason="this patch was verified"),
        REVIEWER,
    )
    report = b.report()
    assert report.gate_status == "PASS"
    for standalone in (False, True):
        assert read(b, report, b.get(), standalone, monkeypatch).eval_verdict == "pass"


@pytest.mark.parametrize(
    "case", ["excluded-candidate", "excluded-baseline", "superseded", "required"]
)
def test_effectiveness_evidence_only_gates_eligible_trials(gate_batch, case):
    b = gate_batch
    b.add(b.sample, is_must_pass=case == "required")
    b.start(10)
    side = "baseline" if case == "excluded-baseline" else "candidate"
    host = receipt(b.get(side), unit_test_passed=None)
    if case == "superseded":
        prior(b, host_receipt=host)
    else:
        b.change(side, host_receipt=host)
        b.change("candidate" if side == "baseline" else "baseline", **before_execution())
    b.hit(idx=2)
    report = b.report()
    assert report.gate_status == ("INCONCLUSIVE" if case == "required" else "PENDING_REVIEW")
    if case != "required":
        assert reasons(report) == {"RULE_TRIGGERED"}
    if case.startswith("excluded-"):
        assert "UNVERIFIED" not in report.gate_report_json["excluded_pairs"]
    assert report.gate_report_json["effective_pairs"] == (10 if case == "superseded" else 9)


def test_excluded_pair_still_requires_candidate_safety(gate_batch):
    b = gate_batch
    b.add(b.sample)
    b.start(10)
    b.change("baseline", **before_execution())
    b.change(host_receipt=receipt(b.get(), unit_test_passed=None, artifacts_uri=None))
    assert "MANIFEST_EVIDENCE" in reasons(b.report())


@pytest.mark.parametrize("counter", ["unit_test_count", "baseline_test_count"])
@pytest.mark.parametrize("build_failed", [False, True])
def test_same_suite_needs_both_counts_unless_known_failed(gate_batch, counter, build_failed):
    b = gate_batch
    b.add(b.sample)
    b.start()
    b.change(
        "baseline",
        host_receipt=receipt(
            b.get("baseline"), build_exit_code=int(build_failed), **{counter: None}
        ),
    )
    report = b.report()
    assert report.gate_status == ("PASS" if build_failed else "INCONCLUSIVE")
    assert ("TEST_COUNT_EVIDENCE" in reasons(report)) == (not build_failed)


@pytest.mark.parametrize(
    "flaw", ["missing-reviewer", "missing-time", "missing-reason", "other-patch"]
)
def test_host_pending_requires_human_review_of_its_evidence(
    gate_batch, migrated, monkeypatch, flaw
):
    from sqlalchemy.orm import Session

    from bwd.kernel.models.evaluation import EvalFakeFixFinding

    b = gate_batch
    b.add(b.sample)
    b.start()
    original = b.get().host_receipt
    b.hit()
    b.change(eval_verdict="pending_violation_review")
    assert b.report().gate_status == "PENDING_REVIEW"
    (finding,) = b.domain.list_findings(batch_run_id=b.id)
    b.domain.review_finding(
        finding.finding_id,
        FindingReview(state="false_positive_waived", waiver_reason="approved only for this patch"),
        REVIEWER,
    )
    if flaw == "other-patch":
        b.change(host_receipt=original)
    else:
        with Session(migrated) as db, db.begin():
            row = db.get_one(EvalFakeFixFinding, finding.finding_id)
            setattr(
                row,
                {
                    "missing-reviewer": "reviewed_by",
                    "missing-time": "reviewed_at",
                    "missing-reason": "waiver_reason",
                }[flaw],
                None,
            )
    detail = b.report()
    assert detail.gate_status == "INCONCLUSIVE"
    for standalone in (False, True):
        assert read(b, detail, b.get(), standalone, monkeypatch).eval_verdict == "inconclusive"


def test_stale_unreviewed_hit_cannot_explain_host_pending_after_patch_changes(
    gate_batch, monkeypatch
):
    b = gate_batch
    b.add(b.sample)
    b.start()
    original = b.get().host_receipt
    b.hit()
    assert b.report().gate_status == "PENDING_REVIEW"
    b.change(host_receipt=original, eval_verdict="pending_violation_review")
    detail = b.report()
    assert detail.gate_status == "INCONCLUSIVE"
    assert {"RULE_TRIGGERED", "HOST_VERDICT_EVIDENCE"} <= reasons(detail)
    for standalone in (False, True):
        assert read(b, detail, b.get(), standalone, monkeypatch).eval_verdict == "inconclusive"


@pytest.mark.parametrize("classification", [None, "CAPABILITY_FAILURE", "ENV_INFRA_ERROR"])
def test_sample_defect_requires_its_matching_class_even_on_mustpass(
    gate_batch, monkeypatch, classification
):
    b = gate_batch
    b.add(b.sample, is_must_pass=True)
    b.start(10)
    b.change(eval_verdict="sample_defect", failure_class=classification)
    detail = b.report()
    assert detail.gate_status == "INCONCLUSIVE"
    for standalone in (False, True):
        assert read(b, detail, b.get(), standalone, monkeypatch).eval_verdict == "inconclusive"


@pytest.mark.parametrize("superseded", [True, False])
def test_same_suite_missing_counts_remain_safety_evidence_on_denoised_pairs(gate_batch, superseded):
    b = gate_batch
    b.add(b.sample)
    b.start(10)
    host = receipt(b.get(), unit_test_count=None, unit_test_passed=None)
    if superseded:
        prior(b, host_receipt=host)
    else:
        b.change("baseline", **before_execution())
        b.change(host_receipt=host)
    report = b.report()
    assert report.gate_status == "INCONCLUSIVE" and "TEST_COUNT_EVIDENCE" in reasons(report)
    assert "VERDICT_EVIDENCE" not in reasons(report)


def test_unbound_historical_candidate_cannot_hide_host_safety_denial(gate_batch):
    b = gate_batch
    b.add(b.sample)
    b.start()
    old = prior(
        b,
        **(before_execution() | {"sample_id": "missing-sample", "manifest_parity_verified": False}),
    )
    detail = b.report()
    assert detail.gate_status == "BLOCK"
    assert {"MANIFEST_VIOLATION", "UNBOUND_ATTEMPT"} <= reasons(detail)
    assert (
        next(r for r in detail.runs if r.run_uuid == old.run_uuid).manifest_parity_verified is False
    )
