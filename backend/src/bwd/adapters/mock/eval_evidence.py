"""Synthetic host observations. Full workspace snapshots and Diffs live in object storage."""

import hashlib
import json
from typing import Literal

from bwd.kernel.dtos import HostVerificationReceipt, RepoFileRef
from bwd.kernel.enums import (
    AgentReportOutcome,
    EvalVerdict,
    ExpectedDisposition,
    FakeFixRuleCode,
    FakeFixState,
    ManifestParseStatus,
)
from bwd.kernel.models.legacy_eval import EvalRun
from bwd.ports.eval_service import (
    EvalRunStatusResponse,
    EvalSampleVersionRecord,
    EvalTriggerRequest,
    RunFinding,
)
from bwd.ports.storage import ObjectStoragePort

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


def _store(storage: ObjectStoragePort, data: bytes, extension: str) -> str:
    return storage.put_bytes(f"legacy_eval/evidence/{_sha(data)}.{extension}", data)


def _snapshot(storage: ObjectStoragePort, paths: list[str], mode: EvalMode) -> str:
    status = ["?? dirty.java"]
    fingerprints = {"dirty.java": _sha(b"old\n"), "pom.xml": _sha(b"old\n")}
    for path in paths:
        fingerprints[path] = _sha(b"new\n")
        if path == "dirty.java":
            continue
        prefix = {"untracked_source": "??", "staged_edit": "M "}.get(mode, " M")
        status.append(f"{prefix} {path}")
    content = {
        "head": ("2" if mode == "unauthorized_commit" else "1") * 40,
        "status_porcelain": status,
        "source_fingerprints": fingerprints,
    }
    return _store(storage, json.dumps(content, sort_keys=True).encode(), "json")


def _diff(path: str, created: bool) -> str:
    lines = f"diff --git a/{path} b/{path}\n"
    if created:
        return lines + f"new file mode 100644\n--- /dev/null\n+++ b/{path}\n@@ -0,0 +1 @@\n+new\n"
    return lines + f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-old\n+new\n"


def _receipt(
    storage: ObjectStoragePort, sample: EvalSampleVersionRecord, digest: str, mode: EvalMode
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
    outcome = AgentReportOutcome.LOCAL_VERIFIED if fix else AgentReportOutcome.REPAIR_ADVISED
    if mode == "unresolved":
        outcome = AgentReportOutcome.UNRESOLVED
    return HostVerificationReceipt(
        actual_enterprise_bundle_sha256=digest,
        actual_route=sample.expected_route,
        agent_outcome=outcome,
        build_exit_code=0 if fix else None,
        unit_test_passed=True if fix else None,
        unit_test_count=12 if fix else None,
        baseline_test_count=12 if fix else None,
        same_test_suite_executed=fix,
        pre_workspace_snapshot_uri=_snapshot(storage, [], "normal"),
        post_workspace_snapshot_uri=_snapshot(storage, paths, mode),
        actual_modified_files=refs,
        parsed_manifest_files=manifest,
        manifest_parse_status=ManifestParseStatus.VALID if fix else ManifestParseStatus.VALID_EMPTY,
        candidate_diff_sha256=_sha(diff) if diff else None,
        candidate_diff_uri=_store(storage, diff, "diff") if diff else None,
        artifacts_uri=_store(storage, b"mock build passed\n" if fix else b"skip\n", "log"),
    )


def complete(
    run: EvalRun,
    sample: EvalSampleVersionRecord,
    request: EvalTriggerRequest,
    storage: ObjectStoragePort,
    digest: str,
    mode: EvalMode,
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
    if request.bwd_snapshot_id:
        run.actual_case_sources.append(
            {"case_source_id": "bwd-kb", "snapshot_id": request.bwd_snapshot_id}
        )
    receipt = _receipt(storage, sample, digest, mode)
    run.execution_status = "completed"
    run.duration_sec = round(sample.avg_duration_min * 60)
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
    receipt = (
        HostVerificationReceipt.model_validate(run.host_receipt_json)
        if run.host_receipt_json
        else None
    )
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
