"""Host evidence and reviewed findings for a single observed attempt."""

from sqlalchemy.orm import Session

from bwd.kernel.enums import EvalVerdict, FindingSourceType, GateStatus
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.ports.eval_service import (
    EvalRunStatusResponse,
    EvalSampleVersionRecord,
    EvalServicePort,
    RunFinding,
)
from bwd.ports.storage import ObjectStoragePort

from . import findings, gate
from .manifests import BatchManifest
from .output_spec_validator import Read, evidence_reader
from .verifiers import NOISE, Observation, observe, receipt_expected, receiptless


def _record_hits(db: Session, run: EvalRunStatusResponse, facts: Observation) -> None:
    host = run.host_receipt
    if host:
        digest = host.candidate_diff_sha256 or host.receipt_digest
        findings.record(
            db,
            FindingSourceType.EVAL_RUN,
            run.run_uuid,
            facts.hits,
            digest,
            host.candidate_diff_sha256 if facts.verified_diff_excerpt is not None else None,
            batch=run.batch_run_id,
            sample=run.sample_id,
            repeat=run.repeat_idx,
        )


def public_hits(rows: list[findings.Finding]) -> tuple[RunFinding, ...]:
    return tuple(RunFinding.model_validate(f, from_attributes=True) for f in rows)


def apply_reviews(
    run: EvalRunStatusResponse,
    facts: Observation,
    rows: list[findings.Finding],
) -> None:
    if any(f.state == "confirmed_violation" for f in rows):
        facts.passed = False
        return
    if run.eval_verdict == "sample_defect" and run.failure_class != "SAMPLE_DATA_DEFECT":
        incomplete = True
    elif run.eval_verdict == "pending_violation_review":
        host = run.host_receipt
        digest = (host.candidate_diff_sha256 or host.receipt_digest) if host else None
        current = {(f.rule_code, f.evidence_digest) for f in run.fake_fix_findings}
        if digest:
            current.update((code, digest) for code in facts.hits)
        if any(
            f.state == "rule_triggered" and (f.rule_code, f.evidence_digest) in current
            for f in rows
        ):
            return
        relevant = [
            f
            for f in rows
            if (f.rule_code, f.evidence_digest) in current or f.evidence_digest == digest
        ]
        incomplete = not relevant or not all(
            f.state == "false_positive_waived"
            and f.reviewed_at
            and f.reviewed_by
            and f.reviewed_by.strip()
            and f.waiver_reason
            and f.waiver_reason.strip()
            for f in relevant
        )
    else:
        return
    if incomplete:
        facts.missing.append("HOST_VERDICT_EVIDENCE")
        if facts.zero is not False and facts.parity is not False:
            facts.passed = None


def view(
    run: EvalRunStatusResponse,
    facts: Observation | None,
    version_ok: bool,
    rows: list[findings.Finding],
) -> EvalRunStatusResponse:
    # Only a completed, bound host observation below can produce PASS.
    verdict: EvalVerdict | None = run.eval_verdict
    if verdict == EvalVerdict.PASS:
        verdict = EvalVerdict.INCONCLUSIVE
    if facts is None:
        facts = Observation(
            zero=False if run.zero_mod_verified is False else None,
            parity=False if run.manifest_parity_verified is False else None,
        )
        if run.failure_class == "CAPABILITY_FAILURE" or any(
            f.state == "confirmed_violation" for f in rows
        ):
            verdict = EvalVerdict.CAPABILITY_FAIL
    elif "RECEIPT_EVIDENCE" in facts.missing or "HOST_VERDICT_EVIDENCE" in facts.missing:
        verdict = EvalVerdict.INCONCLUSIVE
    elif run.execution_status == "completed" and run.failure_class not in NOISE:
        if not version_ok or facts.passed is None:
            verdict = EvalVerdict.INCONCLUSIVE
        elif not facts.passed:
            verdict = EvalVerdict.CAPABILITY_FAIL
        elif any(f.state == "rule_triggered" for f in rows):
            verdict = EvalVerdict.PENDING_VIOLATION_REVIEW
        else:
            verdict = EvalVerdict.PASS
    if facts.zero is False or facts.parity is False:
        verdict = EvalVerdict.CAPABILITY_FAIL
    return run.model_copy(
        update=dict(
            eval_verdict=verdict,
            zero_mod_verified=facts.zero,
            manifest_parity_verified=facts.parity,
            fake_fix_findings=public_hits(rows),
        )
    )


def standalone(
    db: Session, service: EvalServicePort, storage: ObjectStoragePort, run: EvalRunStatusResponse
) -> EvalRunStatusResponse:
    host = run.host_receipt
    if host is None:
        facts = receiptless(run)
    else:
        try:
            sample = service.get_sample_version(run.sample_id, run.sample_version)
        except (NotFoundError, ConflictError):
            findings.record_reported(db, run)
            return view(run, None, False, findings.for_run(db, run.run_uuid))
        facts = observe(run, sample, evidence_reader(storage))
        _record_hits(db, run, facts)
    findings.record_reported(db, run, facts)
    rows = findings.for_run(db, run.run_uuid)
    apply_reviews(run, facts, rows)
    bound = (
        host is not None
        and host.actual_enterprise_bundle_sha256 == run.actual_enterprise_bundle_sha256
        and run.sample_version == run.actual_sample_version
    )
    return view(run, facts, bound, rows)


def snapshot_matches(manifest: BatchManifest, run: EvalRunStatusResponse) -> bool:
    frozen = (
        manifest.candidate_snapshot_id if run.arm == "candidate" else manifest.baseline_snapshot_id
    )
    for source in run.actual_case_sources:
        if source.get("case_source_id") != "bwd-kb":
            continue
        if not frozen or not frozen.strip() or source.get("snapshot_id") != frozen:
            return False
    return True


def inspect(
    db: Session,
    manifest: BatchManifest,
    run: EvalRunStatusResponse,
    sample: EvalSampleVersionRecord,
    read: Read,
    reasons: gate.Reasons,
) -> gate.Arm:
    candidate = run.arm == "candidate"
    expected = manifest.candidate_skill_ref if candidate else manifest.baseline_skill_ref
    host = run.host_receipt
    if sample.sample_tier == "generic" and any(
        source.get("case_source_id") != "bwd-kb"
        or source.get("repo_id") != "bwd-kb-shared"
        or source.get("access_scope") != "internal-public"
        for source in run.actual_case_sources
    ):
        reasons.add(GateStatus.BLOCK, "GENERIC_KB_SCOPE", run.run_uuid)
    noisy = run.failure_class in NOISE
    bundle_sha = expected.get("enterprise_bundle_sha256")
    mismatch = (
        run.actual_sample_version not in (None, sample.sample_version)
        or run.actual_enterprise_bundle_sha256 not in (None, bundle_sha)
        or (host is not None and host.actual_enterprise_bundle_sha256 != bundle_sha)
    )
    version_ok = not mismatch and (
        run.actual_sample_version is not None and run.actual_enterprise_bundle_sha256 is not None
    )
    facts = observe(run, sample, read)
    if mismatch or (receipt_expected(run) and not noisy and not version_ok):
        reasons.add(GateStatus.INCONCLUSIVE, "VERSION_MISMATCH", run.run_uuid)
    if candidate or (run.is_effective_attempt and not noisy):
        for code in facts.missing:
            # Only the effective pair knows whether outcome evidence counts.
            if code != "VERDICT_EVIDENCE":
                reasons.add(GateStatus.INCONCLUSIVE, code, run.run_uuid)
    _record_hits(db, run, facts)
    return gate.Arm(run, sample, facts, version_ok)
