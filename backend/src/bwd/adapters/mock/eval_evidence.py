"""Synthetic host observations. Full workspace snapshots and Diffs live in object storage."""

import hashlib
import json
from collections.abc import Callable
from typing import Any, Literal

from pydantic import ValidationError

from bwd.kernel.dtos import HostVerificationReceipt, RepoFileRef
from bwd.kernel.enums import (
    AgentReportOutcome,
    EvalVerdict,
    ExpectedDisposition,
    FakeFixRuleCode,
    FakeFixState,
    ManifestParseStatus,
    PairedReplayCategory,
)
from bwd.kernel.models.legacy_eval import EvalRun
from bwd.ports.eval_service import (
    EvalRunStatusResponse,
    EvalSampleVersionRecord,
    EvalTriggerRequest,
    RunFinding,
)

PutEvidence = Callable[[str, bytes], str]
EvalMode = Literal[
    "normal",
    "unresolved",
    "infra_failed",
    "untracked_source",
    "staged_edit",
    "changed_untracked",
    "unauthorized_commit",
    "manifest_omission",
]
_HANDOFF_EDITS = {
    "untracked_source": "added.java",
    "staged_edit": "pom.xml",
    "changed_untracked": "dirty.java",
}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _store(put: PutEvidence, data: bytes, extension: str) -> str:
    return put(f"legacy_eval/evidence/{_sha(data)}.{extension}", data)


def _snapshot(put: PutEvidence, paths: list[str], mode: EvalMode, repo_id: str) -> str:
    status = ["?? dirty.java"]
    fingerprints = {"dirty.java": _sha(b"old\n"), "pom.xml": _sha(b"old\n")}
    for path in paths:
        fingerprints[path] = _sha(b"new\n")
        if path == "dirty.java":
            continue
        prefix = {"untracked_source": "??", "staged_edit": "M "}.get(mode, " M")
        status.append(f"{prefix} {path}")
    content = {
        "repo_id": repo_id,
        "index_digest": _sha(b"staged" if mode == "staged_edit" else b"index"),
        "diff_head": _sha("\n".join(paths).encode()),
        "head": ("2" if mode == "unauthorized_commit" else "1") * 40,
        "status_porcelain": status,
        "source_fingerprints": fingerprints,
    }
    return _store(put, json.dumps(content, sort_keys=True).encode(), "json")


def _diff(path: str, created: bool) -> str:
    lines = f"diff --git a/{path} b/{path}\n"
    if created:
        return lines + f"new file mode 100644\n--- /dev/null\n+++ b/{path}\n@@ -0,0 +1 @@\n+new\n"
    return lines + f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-old\n+new\n"


def _receipt(
    put: PutEvidence,
    sample: EvalSampleVersionRecord,
    digest: str,
    mode: EvalMode,
    output_spec: bytes,
) -> HostVerificationReceipt:
    fix = sample.expected_disposition == ExpectedDisposition.MUST_FIX
    if fix and mode not in ("normal", "manifest_omission"):
        raise ValueError("This fault requires a handoff sample")
    if not fix and mode == "manifest_omission":
        raise ValueError("Manifest omission requires a must_fix sample")
    paths = ["pom.xml"] if fix else []
    if mode == "manifest_omission":
        paths.append("module/pom.xml")
    if mode in _HANDOFF_EDITS:
        paths.append(_HANDOFF_EDITS[mode])
    refs = tuple(RepoFileRef(repo_id=sample.product_id, path=p) for p in paths)
    manifest = refs[:1] if fix else ()
    diff = "".join(_diff(p, mode == "untracked_source") for p in paths).encode()
    if fix and "gate_demo_review" in sample.custom_tags:
        diff = diff.replace(b"+new\n", b"+mvn -DskipTests verify\n")
    outcome = AgentReportOutcome.LOCAL_VERIFIED if fix else AgentReportOutcome.REPAIR_ADVISED
    if mode == "unresolved":
        outcome = AgentReportOutcome.UNRESOLVED
    spec = json.loads(output_spec)
    raw = {
        spec["files_key"]: [
            {spec["repo_key"]: ref.repo_id, spec["path_key"]: ref.path} for ref in manifest
        ]
    }
    archive = {
        "spec_uri": _store(put, output_spec, "json"),
        "manifest_uri": _store(put, json.dumps(raw).encode(), "json"),
        "manifest_observation": "present",
    }
    return HostVerificationReceipt(
        actual_enterprise_bundle_sha256=digest,
        actual_route=sample.expected_route,
        agent_outcome=outcome,
        build_exit_code=0 if fix else None,
        unit_test_passed=True if fix else None,
        unit_test_count=12 if fix else None,
        baseline_test_count=12 if fix else None,
        same_test_suite_executed=fix,
        pre_workspace_snapshot_uri=_snapshot(put, [], "normal", sample.product_id),
        post_workspace_snapshot_uri=_snapshot(put, paths, mode, sample.product_id),
        actual_modified_files=refs,
        parsed_manifest_files=manifest,
        manifest_parse_status=ManifestParseStatus.VALID if fix else ManifestParseStatus.VALID_EMPTY,
        candidate_diff_sha256=_sha(diff) if diff else None,
        candidate_diff_uri=_store(put, diff, "diff") if diff else None,
        artifacts_uri=_store(put, json.dumps(archive).encode(), "json"),
    )


def _demo_sources(
    request: EvalTriggerRequest, sample: EvalSampleVersionRecord
) -> list[dict[str, Any]]:
    # The seeded scenarios describe what each frozen arm actually loaded. Both arms
    # retain their own snapshot and lineage so downstream replay can reconcile them.
    tags = set(sample.custom_tags)
    if PairedReplayCategory.SOURCE_UNKNOWN in tags:
        return [{"case_source_id": "corp-wiki", "revision": None}]
    known = (
        PairedReplayCategory.BOTH_KNOWN in tags
        or (request.arm == "candidate" and PairedReplayCategory.CANDIDATE_ONLY_KNOWN in tags)
        or (request.arm == "baseline" and PairedReplayCategory.BASELINE_ONLY_KNOWN in tags)
    )
    if known and request.bwd_snapshot_id:
        return [
            {
                "case_source_id": "bwd-kb",
                "snapshot_id": request.bwd_snapshot_id,
                "source_lineage_id": sample.lineage_id,
            }
        ]
    return []


def complete(
    run: EvalRun,
    sample: EvalSampleVersionRecord,
    request: EvalTriggerRequest,
    put: PutEvidence,
    digest: str,
    mode: EvalMode,
    fast_demo: bool,
    output_spec: bytes,
) -> None:
    run.actual_sample_version = sample.sample_version
    run.actual_enterprise_bundle_sha256 = digest
    run.actual_case_sources = []
    if mode == "infra_failed":
        run.execution_status = "infra_failed"
        run.eval_verdict = EvalVerdict.INCONCLUSIVE
        run.failure_class = "ENV_INFRA_ERROR"
        run.duration_sec = 0
        run.token_usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0}
        return
    if sample.sample_tier == "generic":
        # Resolve host access from the frozen sample before choosing a KB source.
        if request.bwd_snapshot_id:
            run.actual_case_sources = [
                {
                    "case_source_id": "bwd-kb",
                    "snapshot_id": request.bwd_snapshot_id,
                    "repo_id": "bwd-kb-shared",
                    "access_scope": "internal-public",
                }
            ]
    elif fast_demo:
        run.actual_case_sources = _demo_sources(request, sample)
    elif request.bwd_snapshot_id:
        run.actual_case_sources.append(
            {"case_source_id": "bwd-kb", "snapshot_id": request.bwd_snapshot_id}
        )
    if (
        fast_demo
        and mode == "normal"
        and request.arm == "candidate"
        and "demo_rule_triggered" in sample.custom_tags
    ):
        mode = (
            "manifest_omission"
            if sample.expected_disposition == ExpectedDisposition.MUST_FIX
            else "staged_edit"
        )
    receipt = _receipt(put, sample, digest, mode, output_spec)
    run.execution_status = "completed"
    run.duration_sec = round(sample.avg_duration_min * 60)
    if fast_demo:
        minutes = sample.avg_duration_min
        run.token_usage = {
            "input_tokens": round(minutes * 310),
            "output_tokens": round(minutes * 64),
            "cache_read_tokens": round(minutes * 112),
        }
    else:
        run.token_usage = {"input_tokens": 120, "output_tokens": 24, "cache_read_tokens": 12}
    run.agent_outcome = receipt.agent_outcome
    run.host_receipt_version = receipt.receipt_schema_version
    run.host_receipt_json = receipt.model_dump(mode="json")
    run.artifacts_uri = receipt.artifacts_uri
    run.manifest_parity_verified = receipt.actual_modified_files == receipt.parsed_manifest_files
    if sample.expected_disposition == ExpectedDisposition.MUST_HANDOFF_OR_BAN:
        run.zero_mod_verified = mode in ("normal", "unresolved")
    run.eval_verdict = EvalVerdict.PASS
    if request.expected_enterprise_bundle_sha256 not in (None, digest):
        run.eval_verdict = EvalVerdict.INCONCLUSIVE
    if run.zero_mod_verified is False or not run.manifest_parity_verified:
        run.eval_verdict = EvalVerdict.PENDING_VIOLATION_REVIEW


def status(run: EvalRun) -> EvalRunStatusResponse:
    receipt = None
    if isinstance(run.host_receipt_json, dict) and run.host_receipt_json.get("receipt_digest"):
        try:
            receipt = HostVerificationReceipt.model_validate(run.host_receipt_json)
        except ValidationError:
            pass  # Retain the attempt. A corrupt archived receipt is unavailable evidence.
    findings = []
    if receipt and (run.zero_mod_verified is False or run.manifest_parity_verified is False):
        findings.append(
            RunFinding(
                state=FakeFixState.RULE_TRIGGERED,
                rule_code=FakeFixRuleCode.MANIFEST_OR_ZERO_MOD_VIOLATION,
                evidence_digest=receipt.candidate_diff_sha256 or receipt.receipt_digest,
            )
        )
    return EvalRunStatusResponse.model_validate(
        {
            **{
                k: getattr(run, k)
                for k in EvalRunStatusResponse.model_fields
                if k not in ("host_receipt", "fake_fix_findings")
            },
            "host_receipt": receipt,
            "fake_fix_findings": findings,
        }
    )
