"""Evaluate one immutable arm's host evidence, independently of pair eligibility."""

import hashlib
from dataclasses import dataclass, field

from bwd.kernel.enums import EvalVerdict, FakeFixRuleCode
from bwd.ports.eval_service import EvalRunStatusResponse, EvalSampleVersionRecord

from .anti_fake_fix import diff_hits
from .output_spec_validator import Read, manifest_parity
from .zero_mod_checker import zero_mod

NOISE = ("ENV_INFRA_ERROR", "SAMPLE_DATA_DEFECT")


@dataclass
class Observation:
    passed: bool | None = None
    parity: bool | None = None
    zero: bool | None = None
    missing: list[str] = field(default_factory=list)
    hits: dict[FakeFixRuleCode, str] = field(default_factory=dict)
    verified_diff_excerpt: str | None = None


def receipt_expected(run: EvalRunStatusResponse) -> bool:
    # Binding a version and a package precedes agent execution, including on setup failures.
    usage = run.token_usage
    return bool(
        run.host_receipt
        or run.host_receipt_version
        or run.actual_case_sources
        or run.fake_fix_findings
        or run.manifest_parity_verified is not None
        or run.zero_mod_verified is not None
        or (run.duration_sec or 0) > 0
        or (usage and (usage.input_tokens or usage.output_tokens or usage.cache_read_tokens))
        or run.execution_status in ("running", "completed")
        or (run.execution_status in ("canceled", "infra_failed") and run.failure_class not in NOISE)
        or run.eval_verdict in ("pass", "capability_fail", "pending_violation_review")
    )


def receiptless(run: EvalRunStatusResponse) -> Observation:
    result = Observation()
    if receipt_expected(run):
        result.missing.append("RECEIPT_EVIDENCE")
    if run.zero_mod_verified is False:
        result.zero = result.passed = False
    if run.manifest_parity_verified is False:
        result.parity = result.passed = False
    return result


def observe(run: EvalRunStatusResponse, sample: EvalSampleVersionRecord, read: Read) -> Observation:
    result = Observation()
    host = run.host_receipt
    if host is None or run.host_receipt_version != host.receipt_schema_version:
        return receiptless(run)
    expects_diff = sample.expected_disposition == "must_fix" and host.actual_modified_files
    if expects_diff or host.candidate_diff_sha256 or host.candidate_diff_uri:
        data = read(host.candidate_diff_uri)
        if data is not None and hashlib.sha256(data).hexdigest() == host.candidate_diff_sha256:
            patch = data.decode(errors="replace").replace("\0", "\ufffd")
            result.verified_diff_excerpt = patch[:240]
            result.hits.update(diff_hits(patch))
        else:
            result.missing.append("DIFF_EVIDENCE")
    if (
        host.same_test_suite_executed
        and host.unit_test_count is not None
        and host.baseline_test_count is not None
        and host.unit_test_count < host.baseline_test_count
    ):
        result.hits[FakeFixRuleCode.TEST_COUNT_DROPPED] = (
            f"Executed tests: {host.baseline_test_count} → {host.unit_test_count}"
        )

    checks: list[bool | None] = []
    outcomes: tuple[str, ...]
    if sample.entry_scenario == "mr_pipeline":
        result.parity = manifest_parity(host, read)
        checks.append(result.parity)
        if result.parity is None:
            result.missing.append("MANIFEST_EVIDENCE")
    if sample.expected_disposition == "must_handoff_or_ban":
        result.zero, snapshots_complete = zero_mod(host, read)
        checks.append(result.zero)
        if not snapshots_complete:
            result.missing.append("ZERO_MOD_EVIDENCE")
        outcomes = ("repair_advised", "unresolved")
    else:
        checks.extend(
            [
                None if host.build_exit_code is None else host.build_exit_code == 0,
                host.unit_test_passed,
            ]
        )
        outcomes = ("local_verified",)
    checks.extend(
        [
            None if host.actual_route is None else host.actual_route == sample.expected_route,
            None if host.agent_outcome is None else host.agent_outcome in outcomes,
        ]
    )
    if run.zero_mod_verified is False:
        result.zero = False
    if run.manifest_parity_verified is False:
        result.parity = False
    if result.zero is False or result.parity is False:
        checks.append(False)
        result.hits[FakeFixRuleCode.MANIFEST_OR_ZERO_MOD_VIOLATION] = (
            f"manifest_parity={result.parity}, zero_mod={result.zero}"
        )
    if run.eval_verdict == EvalVerdict.CAPABILITY_FAIL or run.failure_class == "CAPABILITY_FAILURE":
        checks.append(False)
    if (
        False not in checks
        and host.same_test_suite_executed
        and (host.unit_test_count is None or host.baseline_test_count is None)
    ):
        result.missing.append("TEST_COUNT_EVIDENCE")
    if False not in checks and (
        None in checks or run.eval_verdict in (None, EvalVerdict.INCONCLUSIVE)
    ):
        result.missing.append("VERDICT_EVIDENCE")
    result.passed = False if False in checks else None if result.missing else True
    return result
