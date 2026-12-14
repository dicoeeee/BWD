"""Check the frozen planning obligations against the host-verified effective attempts."""

from collections import Counter
from typing import Any

from pydantic import ValidationError

from bwd.kernel.enums import EntryScenario, GateStatus
from bwd.ports.eval_service import EvalRunStatusResponse, SampleRef

from .gate import Reasons
from .manifests import BatchManifest, FrozenPolicy
from .verifiers import NOISE


def policy_for(manifest: BatchManifest, reasons: Reasons) -> FrozenPolicy | None:
    raw = manifest.selection_policy_json
    if raw is None:
        if manifest.gate_rule_version != "v1" or any(
            s.sample_tier is not None for s in manifest.frozen_samples
        ):
            reasons.add(GateStatus.BLOCK, "SELECTION_POLICY", "missing")
        return None
    try:
        policy = FrozenPolicy.model_validate(raw)
    except ValidationError:
        reasons.add(GateStatus.BLOCK, "SELECTION_POLICY", "invalid or unsupported")
        return None
    if policy.skill_id != manifest.skill_id or len(set(policy.supported_entry_scenarios)) != len(
        policy.supported_entry_scenarios
    ):
        reasons.add(GateStatus.BLOCK, "SELECTION_POLICY", "Skill identity or declared entries")
    members = {
        SampleRef(sample_id=s.sample_id, sample_version=s.candidate_sample_version): s
        for s in manifest.frozen_samples
    }
    for reason, refs in (
        ("target", policy.target_refs),
        ("generic_p0", policy.required_generic_p0_refs),
        ("scoped_p0", policy.required_scoped_p0_refs),
        ("cross_scenario", policy.cross_scenario_refs),
        ("policy_migration", policy.migration_refs),
    ):
        for ref in refs:
            member = members.get(ref)
            if member is None or reason not in member.inclusion_reasons:
                reasons.add(
                    GateStatus.BLOCK,
                    "SELECTION_POLICY",
                    f"{reason}:{ref.sample_id}@{ref.sample_version}",
                )
        if set(refs) != {ref for ref, s in members.items() if reason in s.inclusion_reasons}:
            reasons.add(GateStatus.BLOCK, "SELECTION_POLICY", reason)
    return policy


def coverage(
    manifest: BatchManifest,
    policy: FrozenPolicy,
    runs: list[EvalRunStatusResponse],
    reasons: Reasons,
    uncertain_entries: set[str],
) -> dict[str, Any]:
    members = {s.sample_id: s for s in manifest.frozen_samples}
    passes: Counter[str] = Counter()
    for run in runs:
        member = members.get(run.sample_id)
        if (
            member
            and member.entry_scenario
            and run.arm == "candidate"
            and run.is_effective_attempt
            and run.repeat_idx is not None
            and 1 <= run.repeat_idx <= member.repeats
            and run.host_receipt is not None
            and run.failure_class not in NOISE
            and run.execution_status == "completed"
            and run.eval_verdict == "pass"
            and run.actual_sample_version == member.candidate_sample_version
            and run.actual_enterprise_bundle_sha256 == manifest.s8b_enterprise_bundle_sha256
        ):
            passes[member.entry_scenario] += 1
    entries = policy.supported_entry_scenarios
    missing = [e.value for e in entries if not passes[e]]
    if manifest.is_standard_release:
        for entry in missing:
            # Distinguish a missing KB binding from a demonstrated capability failure.
            severity = GateStatus.INCONCLUSIVE if entry in uncertain_entries else GateStatus.BLOCK
            reasons.add(severity, "NO_PASSING_ENTRY", entry)
    by_tier = {}
    for tier, refs in (
        ("generic", policy.required_generic_p0_refs),
        ("scoped", policy.required_scoped_p0_refs),
    ):
        passed = 0
        for ref in refs:
            member = members.get(ref.sample_id)
            trials = [
                r
                for r in runs
                if r.sample_id == ref.sample_id
                and r.arm == "candidate"
                and r.is_effective_attempt
                and r.actual_sample_version == ref.sample_version
            ]
            if member and {
                r.repeat_idx
                for r in trials
                if r.eval_verdict == "pass"
                and r.host_receipt is not None
                and r.failure_class not in NOISE
                and r.execution_status == "completed"
                and r.actual_enterprise_bundle_sha256 == manifest.s8b_enterprise_bundle_sha256
            } == set(range(1, member.repeats + 1)):
                passed += 1
            elif any(r.eval_verdict == "capability_fail" for r in trials):
                reasons.add(GateStatus.BLOCK, f"{tier.upper()}_P0_FAIL", ref.sample_id)
            elif any(r.eval_verdict == "pending_violation_review" for r in trials):
                reasons.add(GateStatus.PENDING_REVIEW, f"{tier.upper()}_P0_REVIEW", ref.sample_id)
            else:
                reasons.add(GateStatus.INCONCLUSIVE, f"{tier.upper()}_P0_EVIDENCE", ref.sample_id)
        by_tier[tier] = {"required": len(refs), "passed": passed}
    return dict(
        uncovered_slices=missing,
        tier_breakdown={
            **by_tier,
            "entry_pass_counts": {e.value: passes[e] for e in entries},
            "not_applicable": [e.value for e in EntryScenario if e not in entries],
        },
    )
