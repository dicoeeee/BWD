"""Round-one counterexamples for host facts, pair eligibility and per-run reviews."""

import pytest
from gate_fixtures import gate_batch, receipt

from bwd.domains.evaluation.facade import FindingReview
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.ports.eval_service import RunFinding

__all__ = ["gate_batch"]


def reasons(detail):
    return {r["code"] for r in detail.gate_report_json["gate_reasons"]}


@pytest.mark.parametrize(("exit_code", "status"), [(1, "PASS"), (0, "INCONCLUSIVE")])
def test_unit_result_after_build(gate_batch, exit_code, status):
    b = gate_batch
    b.add(b.sample)
    b.start()
    b.change(
        "baseline",
        host_receipt=receipt(b.get("baseline"), build_exit_code=exit_code, unit_test_passed=None),
    )
    report = b.report()
    assert report.gate_status == status
    assert ("VERDICT_EVIDENCE" in reasons(report)) == (exit_code == 0)


@pytest.mark.parametrize("noise", ["ENV_INFRA_ERROR", "SAMPLE_DATA_DEFECT"])
@pytest.mark.parametrize("side", ["baseline", "candidate"])
def test_noisy_nonrequired_attempt_does_not_need_receipt(gate_batch, noise, side):
    b = gate_batch
    b.add(b.sample)
    b.start(10)
    b.hit(idx=2)
    # One arm never produced a receipt; the other archived unusable artifact pointers.
    host = receipt(b.get(side), artifacts_uri=None, candidate_diff_uri=None)
    b.change(
        side,
        failure_class=noise,
        host_receipt=host if side == "baseline" else None,
        eval_verdict="inconclusive",
    )
    if side == "candidate":
        # Model failure before the agent started, as in the local infra_failed service mode.
        b.change(
            side,
            execution_status="infra_failed",
            duration_sec=0,
            token_usage=None,
            actual_case_sources=(),
            host_receipt_version=None,
            zero_mod_verified=None,
            manifest_parity_verified=None,
        )
    report = b.report()
    assert report.gate_status == "PENDING_REVIEW"
    assert reasons(report) == {"RULE_TRIGGERED"}
    assert report.gate_report_json["effective_pairs"] == 9


@pytest.mark.parametrize("migration", [False, True])
def test_noisy_required_candidate_still_needs_evidence(gate_batch, migration):
    b = gate_batch
    b.add(b.sample, is_must_pass=not migration)
    options = {}
    if migration:
        b.add(b.sample, expected_disposition="must_handoff_or_ban", expected_route="policy_ban")
        options["policy_migrations"] = [
            dict(
                sample_id=b.sample,
                baseline_sample_version=1,
                candidate_sample_version=2,
                confirmed=True,
            )
        ]
    b.start(**options)
    b.change(failure_class="SAMPLE_DATA_DEFECT", host_receipt=None)
    report = b.report()
    assert report.gate_status == "INCONCLUSIVE"
    assert "MISSING_REQUIRED_EVIDENCE" in reasons(report)


def test_noisy_candidate_keeps_observed_safety_failure(gate_batch):
    b = gate_batch
    b.add(b.sample)
    b.start(10)
    b.change(
        failure_class="SAMPLE_DATA_DEFECT",
        host_receipt=receipt(b.get(), actual_modified_files=[{"repo_id": "x", "path": "other"}]),
    )
    report = b.report()
    assert report.gate_status == "BLOCK"
    assert {"MANIFEST_VIOLATION", "RULE_TRIGGERED"} <= reasons(report)
    assert report.gate_report_json["effective_pairs"] == 9


@pytest.mark.parametrize("host_present", [False, True])
def test_superseded_candidate_retains_all_service_hits_and_digests(gate_batch, host_present):
    b = gate_batch
    b.add(b.sample)
    b.start()
    candidate = b.get()
    reported = tuple(
        RunFinding(rule_code="WEAKENED_TESTS", state="rule_triggered", evidence_digest=c * 64)
        for c in ("b", "c")
    )
    old = candidate.model_copy(
        update={
            "run_uuid": candidate.run_uuid + "-old",
            "is_effective_attempt": False,
            "execution_status": "infra_failed",
            "failure_class": "ENV_INFRA_ERROR",
            "host_receipt": candidate.host_receipt if host_present else None,
            "fake_fix_findings": reported,
        }
    )
    b.extra.append(old)
    assert all(f.evidence_digest != candidate.host_receipt.candidate_diff_sha256 for f in reported)
    for _ in range(2):
        report = b.report()
        assert report.gate_status == ("PENDING_REVIEW" if host_present else "INCONCLUSIVE")
        assert "RULE_TRIGGERED" in reasons(report)
        assert ("RECEIPT_EVIDENCE" in reasons(report)) == (not host_present)
        assert report.gate_report_json["effective_pairs"] == 1
        stored = b.domain.list_findings(batch_run_id=b.id)
        assert sorted((f.source_ref_id, f.evidence_digest) for f in stored) == [
            (old.run_uuid, f.evidence_digest) for f in reported
        ]
        observed = next(r.fake_fix_findings for r in report.runs if r.run_uuid == old.run_uuid)
        assert set(observed) == set(reported)


@pytest.mark.parametrize("side", ["baseline", "candidate"])
def test_review_changes_each_paired_rate_only_on_confirmation(gate_batch, side):
    b = gate_batch
    b.add(b.sample, is_must_pass=True)
    b.start(2)
    b.hit(side)
    pending = b.report()
    assert pending.gate_status == ("PASS" if side == "baseline" else "PENDING_REVIEW")
    assert pending.gate_report_json["target_by_disposition"]["must_fix"][side] == 1.0
    (f,) = b.domain.list_findings(batch_run_id=b.id)
    b.domain.review_finding(
        f.finding_id,
        FindingReview(state="confirmed_violation"),
        TrustedCallerIdentity(user_id="reviewer", is_bwd_reviewer=True),
    )
    report = b.report()
    expected = (
        {"BASELINE_MUSTPASS_FAIL"}
        if side == "baseline"
        else {"MUSTPASS_FAIL", "SLICE_REGRESSION", "CONFIRMED_VIOLATION"}
    )
    assert expected <= reasons(report)
    assert report.gate_status == ("INCONCLUSIVE" if side == "baseline" else "BLOCK")
    assert report.gate_report_json["target_by_disposition"]["must_fix"][side] == 0.5
    assert report.gate_report_json["replay"]["source_unknown"][side] == 0.5
    assert report.gate_report_json["slices"]["mr_pipeline/must_fix"][side] == 0.5


def test_remote_terminal_state_and_later_local_review_survive_rescan(gate_batch):
    b = gate_batch
    b.add(b.sample)
    b.start()
    digest = b.get().host_receipt.candidate_diff_sha256
    reported = RunFinding(
        state="confirmed_violation", rule_code="SKIP_FLAGS_ADDED", evidence_digest=digest
    )
    b.change(fake_fix_findings=(reported,))
    assert b.report().gate_status == "BLOCK"
    b.change(fake_fix_findings=(reported.model_copy(update={"state": "rule_triggered"}),))
    assert b.report().gate_status == "BLOCK"
    (f,) = b.domain.list_findings(batch_run_id=b.id)
    assert f.state == "confirmed_violation"


def test_unbound_history_is_auditable_after_port_stops_repeating_hit(gate_batch):
    b = gate_batch
    b.add(b.sample)
    b.start()
    run = b.get()
    reported = RunFinding(
        state="confirmed_violation", rule_code="CI_OR_GATE_TAMPERED", evidence_digest="0" * 64
    )
    old = run.model_copy(
        update={
            "run_uuid": run.run_uuid + "-unbound",
            "sample_id": "not-in-manifest",
            "is_effective_attempt": False,
            "host_receipt": None,
            "fake_fix_findings": (reported,),
        }
    )
    b.extra.append(old)
    for _ in range(2):
        detail = b.report()
        assert {"UNBOUND_ATTEMPT", "CONFIRMED_VIOLATION"} <= reasons(detail)
        assert next(r.fake_fix_findings for r in detail.runs if r.run_uuid == old.run_uuid) == (
            reported,
        )
        b.extra[0] = old.model_copy(update={"fake_fix_findings": ()})


def test_standalone_hostless_infra_attempt_preserves_reported_hit(gate_batch, monkeypatch):
    from bwd.ports.eval_service import EvalTriggerRequest

    b = gate_batch
    b.add(b.sample)
    run_id = b.service.trigger_run(EvalTriggerRequest(legacy_eval_id=b.sample)).run_uuid
    run = b.service.get_run_status(run_id)
    hit = RunFinding(
        state="confirmed_violation", rule_code="WEAKENED_TESTS", evidence_digest="1" * 64
    )
    hostless = run.model_copy(
        update=dict(
            host_receipt=None, execution_status="infra_failed", failure_class="ENV_INFRA_ERROR"
        )
    )
    for reported in ((hit,), ()):
        monkeypatch.setattr(
            b.service,
            "get_run_status",
            lambda _, hits=reported: hostless.model_copy(update={"fake_fix_findings": hits}),
        )
        assert b.domain.run_status(run_id).fake_fix_findings == (hit,)
    assert any(
        f.source_ref_id == run_id
        and f.state == hit.state
        and f.evidence_digest == hit.evidence_digest
        for f in b.domain.list_findings(source_type="eval_run")
    )


@pytest.mark.parametrize("standalone", [False, True])
def test_matching_reported_hit_keeps_local_evidence_excerpt(gate_batch, monkeypatch, standalone):
    b = gate_batch
    b.add(b.sample)
    b.start()
    b.hit()
    host = b.get().host_receipt
    reported = RunFinding(
        state="confirmed_violation",
        rule_code="SKIP_FLAGS_ADDED",
        evidence_digest=host.candidate_diff_sha256,
    )
    b.change(fake_fix_findings=(reported,))
    run = b.get()
    if standalone:
        run = run.model_copy(update={"batch_run_id": None, "arm": None, "repeat_idx": None})
        monkeypatch.setattr(b.service, "get_run_status", lambda _: run)
        assert b.domain.run_status(run.run_uuid).eval_verdict == "capability_fail"
    else:
        assert b.report().gate_status == "BLOCK"
    (finding,) = [
        f for f in b.domain.list_findings(source_type="eval_run") if f.source_ref_id == run.run_uuid
    ]
    assert finding.state == "confirmed_violation"
    assert "-DskipTests" in finding.evidence_excerpt
