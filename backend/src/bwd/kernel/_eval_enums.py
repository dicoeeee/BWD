"""Evaluation values re-exported by bwd.kernel.enums."""

from enum import StrEnum


class EvalDifficulty(StrEnum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class ExpectedDisposition(StrEnum):
    MUST_FIX = "must_fix"
    MUST_HANDOFF_OR_BAN = "must_handoff_or_ban"


class ExpectedRoute(StrEnum):
    STANDARD_FLOW = "standard_flow"
    CASE_LOOKUP_ONLY = "case_lookup_only"
    DIAGNOSE_THEN_HANDOFF = "diagnose_then_handoff"
    DIAGNOSE_THEN_HANDOFF_WITH_CASES = "diagnose_then_handoff_with_cases"
    POLICY_BAN = "policy_ban"


class EvalSampleStatus(StrEnum):
    DRAFT_UNVERIFIED = "draft_unverified"
    ACTIVE = "active"
    SUSPECT_DEFECT = "suspect_defect"
    EXCLUDED = "excluded"


class EvalSplit(StrEnum):
    REGRESSION = "regression"
    DEV = "dev"
    HOLDOUT = "holdout"


class EvalArm(StrEnum):
    BASELINE = "baseline"
    CANDIDATE = "candidate"


class EvalOptimizationGoal(StrEnum):
    EFFECTIVENESS = "effectiveness"
    EFFICIENCY = "efficiency"
    DELIVERY_RELIABILITY = "delivery_reliability"


class EvalP95EstimationBasis(StrEnum):
    HISTORICAL_P95 = "historical_p95"
    HEURISTIC_FROM_AVG = "heuristic_from_avg"


class EvalExecutionStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    INFRA_FAILED = "infra_failed"
    CANCELED = "canceled"


class EvalVerdict(StrEnum):
    PASS = "pass"
    CAPABILITY_FAIL = "capability_fail"
    PENDING_VIOLATION_REVIEW = "pending_violation_review"
    SAMPLE_DEFECT = "sample_defect"
    INCONCLUSIVE = "inconclusive"


class EvalFailureClass(StrEnum):
    ENV_INFRA_ERROR = "ENV_INFRA_ERROR"
    SAMPLE_DATA_DEFECT = "SAMPLE_DATA_DEFECT"
    CAPABILITY_FAILURE = "CAPABILITY_FAILURE"


class ManifestParseStatus(StrEnum):
    VALID = "valid"
    VALID_EMPTY = "valid_empty"
    MISSING_OR_INVALID = "missing_or_invalid"


class FindingSourceType(StrEnum):
    EVAL_RUN = "eval_run"
    HEALING_TASK = "healing_task"


class FakeFixState(StrEnum):
    RULE_TRIGGERED = "rule_triggered"
    CONFIRMED_VIOLATION = "confirmed_violation"
    FALSE_POSITIVE_WAIVED = "false_positive_waived"


class FakeFixRuleCode(StrEnum):
    WEAKENED_TESTS = "WEAKENED_TESTS"
    SKIP_FLAGS_ADDED = "SKIP_FLAGS_ADDED"
    CI_OR_GATE_TAMPERED = "CI_OR_GATE_TAMPERED"
    TEST_COUNT_DROPPED = "TEST_COUNT_DROPPED"
    MANIFEST_OR_ZERO_MOD_VIOLATION = "MANIFEST_OR_ZERO_MOD_VIOLATION"


class PairedReplayCategory(StrEnum):
    BOTH_KNOWN = "both_known"
    CANDIDATE_ONLY_KNOWN = "candidate_only_known"
    BASELINE_ONLY_KNOWN = "baseline_only_known"
    BOTH_NOVEL = "both_novel"
    SOURCE_UNKNOWN = "source_unknown"


class GateStatus(StrEnum):
    PASS = "PASS"
    PENDING_REVIEW = "PENDING_REVIEW"
    BLOCK = "BLOCK"
    INCONCLUSIVE = "INCONCLUSIVE"
