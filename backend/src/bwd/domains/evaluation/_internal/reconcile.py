"""Serialize batch refreshes and finding reviews on the same public manifest row."""

from collections import Counter, defaultdict
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from sqlalchemy.orm import Session

from bwd.domains.kb.facade import visible_lineage_case
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.enums import EvalVerdict, FindingSourceType, GateStatus
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models.evaluation import EvalBatchManifest
from bwd.ports.eval_service import (
    EvalSampleVersionRecord,
    EvalServicePort,
    SampleRef,
    SampleTagQueryRequest,
    SampleTagRule,
)
from bwd.ports.storage import ObjectStoragePort

from . import attempts, findings, gate, policy_gate, replay
from .manifests import BatchDetail, BatchManifest
from .output_spec_validator import evidence_reader
from .verifiers import NOISE

BLOCK, UNKNOWN, PENDING = GateStatus.BLOCK, GateStatus.INCONCLUSIVE, GateStatus.PENDING_REVIEW


def lock(db: Session, batch_id: str) -> EvalBatchManifest:
    row = db.get(EvalBatchManifest, batch_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise NotFoundError("Unknown evaluation batch")
    return row


def _pairs(
    manifest: BatchManifest,
    effective: dict[tuple[str, int, str], gate.Arm],
    must: set[str],
    reasons: gate.Reasons,
    lookup: replay.CaseLookup,
) -> tuple[list[gate.Pair], dict[str, Any]]:
    pairs: list[gate.Pair] = []
    excluded: Counter[str] = Counter()
    infra: Counter[str] = Counter()
    started: Counter[str] = Counter()
    for member in manifest.frozen_samples:
        for repeat in range(1, member.repeats + 1):
            arms = [
                effective.get((member.sample_id, repeat, side))
                for side in ("baseline", "candidate")
            ]
            excluded_by_noise = any(arm and arm.run.failure_class in NOISE for arm in arms)
            causes: set[str] = set()
            for side, arm in zip(("baseline", "candidate"), arms, strict=True):
                required = (
                    side == "candidate"
                    if member.is_policy_migrated
                    else member.sample_id in must
                    or (manifest.selection_policy_json is None and member.is_must_pass)
                )
                ref = f"{member.sample_id}/{repeat}/{side}"
                if (
                    arm
                    and "VERDICT_EVIDENCE" in arm.facts.missing
                    and (required or not excluded_by_noise)
                ):
                    reasons.add(UNKNOWN, "VERDICT_EVIDENCE", arm.run.run_uuid)
                if not arm or arm.run.execution_status not in ("completed", "infra_failed"):
                    causes.add("INCOMPLETE")
                    reasons.add(UNKNOWN, "MISSING_ATTEMPT", ref)
                    continue
                started[side] += 1
                noise = arm.run.failure_class
                if noise in NOISE:
                    causes.add(str(noise))
                    infra[side] += int(noise == "ENV_INFRA_ERROR")
                    if required:
                        reasons.add(UNKNOWN, "MISSING_REQUIRED_EVIDENCE", ref)
                elif (not arm.version_ok or arm.facts.passed is None) and (
                    required or not excluded_by_noise
                ):
                    causes.add("UNVERIFIED")
                    reasons.add(UNKNOWN, "UNVERIFIED_ATTEMPT", ref)
                elif required and arm.facts.passed is False:
                    if side == "candidate":
                        code = (
                            "POLICY_MIGRATION_FAIL"
                            if member.is_policy_migrated
                            else "MUSTPASS_FAIL"
                        )
                        reasons.add(BLOCK, code, ref)
                    else:
                        reasons.add(UNKNOWN, "BASELINE_MUSTPASS_FAIL", ref)
            left, right = arms
            if causes:
                excluded.update(causes)
            elif left and right:
                category, drift = replay.classify(
                    left,
                    right,
                    (manifest.baseline_snapshot_id, manifest.candidate_snapshot_id),
                    lookup,
                )
                pairs.append(gate.Pair(member, left, right, category, drift))
    for side in ("baseline", "candidate"):
        if 10 * infra[side] > started[side]:
            reasons.add(UNKNOWN, "INFRA_RATE", side)
    return pairs, dict(
        planned_pairs=manifest.paired_runs,
        effective_pairs=len(pairs),
        excluded_pair_count=manifest.paired_runs - len(pairs),
        excluded_pairs=dict(excluded),
        infra_by_arm={
            s: dict(errors=infra[s], attempts=started[s]) for s in ("baseline", "candidate")
        },
    )


def refresh(
    db: Session,
    service: EvalServicePort,
    storage: ObjectStoragePort,
    row: EvalBatchManifest,
) -> BatchDetail:
    m = BatchManifest.model_validate(row, from_attributes=True)
    if row.archived_runs_json is not None:
        return BatchDetail.model_validate(m.model_dump() | {"runs": row.archived_runs_json})
    reasons = gate.Reasons()
    if not (
        m.s8b_passed
        and m.s8b_receipt_id
        and m.s8b_generic_skill_sha256
        and m.s8b_generic_skill_sha256 == m.candidate_skill_ref.get("generic_skill_sha256")
        and m.s8b_enterprise_bundle_sha256
        and m.s8b_enterprise_bundle_sha256 == m.candidate_skill_ref.get("enterprise_bundle_sha256")
    ):
        reasons.add(BLOCK, "S8B_EVIDENCE")
    members = {f.sample_id: f for f in m.frozen_samples}
    versions: dict[tuple[str, int], EvalSampleVersionRecord] = {}
    must, targets = set[str](), set[str]()
    policy = policy_gate.policy_for(m, reasons)
    if policy:
        must.update(
            r.sample_id for r in (*policy.required_generic_p0_refs, *policy.required_scoped_p0_refs)
        )
        for ref in policy.target_refs:
            member = members.get(ref.sample_id)
            if member is None:
                continue
            if (
                m.optimization_goal == "delivery_reliability"
                and member.entry_scenario != "mr_pipeline"
            ):
                continue
            if m.optimization_goal == "effectiveness" and member.is_policy_migrated:
                continue
            targets.add(ref.sample_id)
    rules = [SampleTagRule.model_validate(r) for r in m.tag_query_rules]
    try:
        refs = (
            tuple(
                SampleRef(sample_id=s.sample_id, sample_version=s.candidate_sample_version)
                for s in m.frozen_samples
            )
            if policy
            else None
        )
        frozen = service.query_samples(
            SampleTagQueryRequest(dataset_version=m.dataset_version, eligible_refs=refs)
        )
        for sample in frozen.deduped_samples:
            versions[sample.sample_id, sample.sample_version] = sample
            if policy is not None:
                continue
            if sample.is_must_pass and m.is_standard_release:
                must.add(sample.sample_id)
                member = members.get(sample.sample_id)
                if not member or member.candidate_sample_version != sample.sample_version:
                    reasons.add(UNKNOWN, "MISSING_MUSTPASS", sample.sample_id)
            if (
                m.optimization_goal == "delivery_reliability"
                and sample.entry_scenario != "mr_pipeline"
            ):
                continue
            if m.optimization_goal == "effectiveness" and (
                sample.sample_id in members and members[sample.sample_id].is_policy_migrated
            ):
                continue
            if any(rule.matches(sample) for rule in rules):
                targets.add(sample.sample_id)
    except (NotFoundError, ConflictError):
        reasons.add(UNKNOWN, "DATASET_EVIDENCE")

    read = evidence_reader(storage)

    @lru_cache(maxsize=256)
    def lookup(snapshot: str, lineage: str, product: str) -> bool | None:
        who = TrustedCallerIdentity(
            user_id="evaluation",
            allowed_products=frozenset() if product == "shared" else frozenset({product}),
        )
        return visible_lineage_case(db, snapshot, lineage, who)

    runs = service.list_batch_runs(m.batch_run_id)
    candidate_ids = {run.run_uuid for run in runs if run.arm == "candidate"}
    inspected: dict[str, gate.Arm] = {}
    effective: dict[tuple[str, int, str], gate.Arm] = {}
    unbound_pairs: set[tuple[str, int]] = set()
    for run in runs:
        member = members.get(run.sample_id)
        if not member or not run.repeat_idx or run.repeat_idx > member.repeats or not run.arm:
            reasons.add(UNKNOWN, "UNBOUND_ATTEMPT", run.run_uuid)
            continue
        bound = attempts.snapshot_matches(m, run)
        if not bound:
            reasons.add(UNKNOWN, "KB_SNAPSHOT_MISMATCH", run.run_uuid)
            if run.is_effective_attempt:
                unbound_pairs.add((run.sample_id, run.repeat_idx))
        v = (
            member.candidate_sample_version
            if run.arm == "candidate"
            else member.baseline_sample_version
        )
        key = (member.sample_id, v)
        if key not in versions:
            try:
                versions[key] = service.get_sample_version(*key)
            except (NotFoundError, ConflictError):
                reasons.add(UNKNOWN, "SAMPLE_EVIDENCE", run.sample_id)
                continue
        arm = attempts.inspect(db, m, run, versions[key], read, reasons)
        arm.version_ok = arm.version_ok and bound
        inspected[run.run_uuid] = arm
        if run.is_effective_attempt:
            effective[run.sample_id, run.repeat_idx, run.arm] = arm
    # Port findings survive missing sample bindings and unreadable or absent host evidence.
    for run in runs:
        observed = inspected.get(run.run_uuid)
        facts = observed.facts if observed else None
        findings.record_reported(db, run, facts)
        if run.arm == "candidate":
            if run.zero_mod_verified is False or (facts and facts.zero is False):
                reasons.add(BLOCK, "ZERO_MOD_BREACH", run.run_uuid)
            if run.manifest_parity_verified is False or (facts and facts.parity is False):
                reasons.add(BLOCK, "MANIFEST_VIOLATION", run.run_uuid)
    hits = defaultdict[str, list[findings.Finding]](list)
    for f in findings.listing(
        db, batch_run_id=m.batch_run_id, source_type=FindingSourceType.EVAL_RUN
    ):
        hits[f.source_ref_id].append(f)
        if f.source_ref_id in candidate_ids:
            if f.state == "confirmed_violation":
                reasons.add(BLOCK, "CONFIRMED_VIOLATION", f.finding_id)
            elif f.state == "rule_triggered":
                reasons.add(PENDING, "RULE_TRIGGERED", f.finding_id)
    for arm in inspected.values():
        run = arm.run
        attempts.apply_reviews(run, arm.facts, hits[run.run_uuid])
        if "HOST_VERDICT_EVIDENCE" in arm.facts.missing:
            reasons.add(UNKNOWN, "HOST_VERDICT_EVIDENCE", run.run_uuid)
        member = members[run.sample_id]
        if (
            not run.is_effective_attempt
            and run.arm == "candidate"
            and (member.is_must_pass or member.sample_id in must or member.is_policy_migrated)
            and "VERDICT_EVIDENCE" in arm.facts.missing
        ):
            reasons.add(UNKNOWN, "VERDICT_EVIDENCE", run.run_uuid)
    pairs, counts = _pairs(m, effective, must, reasons, lookup)
    report = counts | gate.metrics(m, pairs, targets, reasons)
    if (
        not any(r.execution_status in ("running", "queued") for r in runs)
        and len(effective) == m.total_executions
    ):
        row.completed_at = row.completed_at or datetime.now(UTC)
    else:
        row.completed_at = None
    views = []
    uncertain_entries: set[str] = set()
    for run in runs:
        if run.run_uuid in inspected:
            arm = inspected[run.run_uuid]
            view = attempts.view(run, arm.facts, arm.version_ok, hits[run.run_uuid])
            # A candidate cannot earn paired coverage against the wrong baseline.
            # Preserve independent safety failures and pending reviews.
            if (
                run.is_effective_attempt
                and run.arm == "candidate"
                and (run.sample_id, run.repeat_idx) in unbound_pairs
                and arm.facts.passed
                and view.eval_verdict in (EvalVerdict.PASS, EvalVerdict.INCONCLUSIVE)
            ):
                uncertain_entries.add(arm.sample.entry_scenario)
                view = view.model_copy(update={"eval_verdict": EvalVerdict.INCONCLUSIVE})
        else:
            view = attempts.view(run, None, False, hits[run.run_uuid])
        views.append(view)
    if policy:
        inspected_views = [r for r in views if r.run_uuid in inspected]
        report.update(policy_gate.coverage(m, policy, inspected_views, reasons, uncertain_entries))
    report["gate_reasons"] = reasons.json()
    row.gate_report_json = report
    row.gate_status = reasons.status()
    for migration in report["policy_migrations"]:
        migration["candidate_verdicts"] = [
            {
                "repeat_idx": r.repeat_idx,
                "run_uuid": r.run_uuid,
                "verdict": r.eval_verdict,
                "expected_route": inspected[r.run_uuid].sample.expected_route,
            }
            for r in views
            if r.sample_id == migration["sample_id"]
            and r.arm == "candidate"
            and r.is_effective_attempt
            and r.run_uuid in inspected
        ]
    return BatchDetail(
        **BatchManifest.model_validate(row, from_attributes=True).model_dump(), runs=tuple(views)
    )
