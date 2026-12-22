"""Serialized values from contracts/enums.md, including reserved EvalSplit values."""

from enum import StrEnum

from bwd.kernel._eval_enums import EvalArm as EvalArm
from bwd.kernel._eval_enums import EvalDifficulty as EvalDifficulty
from bwd.kernel._eval_enums import EvalExecutionStatus as EvalExecutionStatus
from bwd.kernel._eval_enums import EvalFailureClass as EvalFailureClass
from bwd.kernel._eval_enums import EvalOptimizationGoal as EvalOptimizationGoal
from bwd.kernel._eval_enums import EvalP95EstimationBasis as EvalP95EstimationBasis
from bwd.kernel._eval_enums import EvalSampleStatus as EvalSampleStatus
from bwd.kernel._eval_enums import EvalSplit as EvalSplit
from bwd.kernel._eval_enums import EvalVerdict as EvalVerdict
from bwd.kernel._eval_enums import ExpectedDisposition as ExpectedDisposition
from bwd.kernel._eval_enums import ExpectedRoute as ExpectedRoute
from bwd.kernel._eval_enums import FakeFixRuleCode as FakeFixRuleCode
from bwd.kernel._eval_enums import FakeFixState as FakeFixState
from bwd.kernel._eval_enums import FindingSourceType as FindingSourceType
from bwd.kernel._eval_enums import GateStatus as GateStatus
from bwd.kernel._eval_enums import ManifestParseStatus as ManifestParseStatus
from bwd.kernel._eval_enums import PairedReplayCategory as PairedReplayCategory
from bwd.kernel._skill_enums import BindingLevel as BindingLevel
from bwd.kernel._skill_enums import BindingStatus as BindingStatus
from bwd.kernel._skill_enums import SampleGrade as SampleGrade
from bwd.kernel._skill_enums import SampleTier as SampleTier
from bwd.kernel._skill_enums import SkillResolutionSource as SkillResolutionSource
from bwd.kernel._skill_enums import SkillStatus as SkillStatus


class DiscussionSubject(StrEnum):
    PATTERN = "pattern"
    PROPOSAL = "proposal"


class DiscussionKind(StrEnum):
    QUESTION = "question"
    CONSTRAINT = "constraint"
    DRAFT = "draft"
    AWAITING_EVIDENCE = "awaiting_evidence"
    NO_CHANGE = "no_change"
    EXTERNAL = "external"
    REOPEN = "reopen"


class DiscussionState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    INTERRUPTED = "interrupted"


class EvidenceVerdict(StrEnum):
    SUPPORTS = "supports"
    REFUTES = "refutes"
    PENDING = "pending"


class EntryScenario(StrEnum):
    MR_PIPELINE = "mr_pipeline"
    LOCAL_COMPILE = "local_compile"
    LOCAL_LOG_DOWNLOAD = "local_log_download"
    VERSION_PIPELINE = "version_pipeline"


class SkillRuntimeContext(StrEnum):
    INLINE_CI_JOB = "inline_ci_job"
    LOCAL_CHECKOUT = "local_checkout"
    TERMINAL_REPAIR = "terminal_repair"


class CaseSourceType(StrEnum):
    CORP_WIKI = "corp_wiki"
    BWD_KB = "bwd_kb"
    DUAL = "dual"
    UNQUERIED = "unqueried"


class CaseSourceId(StrEnum):
    BWD_KB = "bwd-kb"
    CORP_WIKI = "corp-wiki"


class OuterFinalStatus(StrEnum):
    SUCCESS = "success"
    FAILED = "failed"
    SKIP = "skip"
    NO_RECEIPT = "no_receipt"
    NOT_APPLICABLE = "not_applicable"


class DiffExtractStatus(StrEnum):
    EXTRACTED = "extracted"
    NOT_APPLICABLE_SKIP = "not_applicable_skip"
    FAILED_MISSING = "failed_missing"


class SchedulerExitReason(StrEnum):
    COMPLETED = "completed"
    TIMEOUT_30M = "timeout_30m"
    INFRA_ERROR = "infra_error"


class AgentReportOutcome(StrEnum):
    LOCAL_VERIFIED = "local_verified"
    REPAIR_ADVISED = "repair_advised"
    UNRESOLVED = "unresolved"


class ClassificationDisposition(StrEnum):
    STANDARD_FLOW = "standard_flow"
    CASE_LOOKUP_ONLY = "case_lookup_only"
    DIAGNOSE_THEN_HANDOFF = "diagnose_then_handoff"
    DIAGNOSE_THEN_HANDOFF_WITH_CASES = "diagnose_then_handoff_with_cases"


class MrLifecycleState(StrEnum):
    OPEN = "open"
    MERGED = "merged"
    CLOSED = "closed"


class SignalTagBase(StrEnum):
    FAKE_FIX_RULE_TRIGGERED = "FAKE_FIX_RULE_TRIGGERED"
    MANIFEST_ERROR = "MANIFEST_ERROR"
    LOCAL_PASS_OUTER_FAIL = "LOCAL_PASS_OUTER_FAIL"
    TIMEOUT_FAIL = "TIMEOUT_FAIL"
    TIMEOUT_SUCCESS = "TIMEOUT_SUCCESS"
    MULTI_ROUND_SUCCESS = "MULTI_ROUND_SUCCESS"
    STD_FLOW_TO_ADVISED = "STD_FLOW_TO_ADVISED"
    UNRESOLVED = "UNRESOLVED"
    POLICY_EXPECTED_HANDOFF = "POLICY_EXPECTED_HANDOFF"
    SINGLE_ROUND_CLEAN_PASS = "SINGLE_ROUND_CLEAN_PASS"


class PostAdoptionLabel(StrEnum):
    ACCEPTED_CLICK = "ACCEPTED_CLICK"
    SUSPECTED_MANUAL_ADOPT = "SUSPECTED_MANUAL_ADOPT"
    SUSPECTED_HUMAN_MODIFIED = "SUSPECTED_HUMAN_MODIFIED"
    SUSPECTED_REPLACED = "SUSPECTED_REPLACED"
    NO_FOLLOWUP = "NO_FOLLOWUP"
    N_A = "N/A"


class DispositionVerdict(StrEnum):
    VALID_HANDOFF = "valid_handoff"
    DEGRADABLE_FIXABLE = "degradable_fixable"
    REPAIR_FAILED = "repair_failed"
    COMPLIANCE_VIOLATION = "compliance_violation"
    EFFICIENCY_ISSUE = "efficiency_issue"
    CLEAN_PASS_CONTROL = "clean_pass_control"


class AttributionType(StrEnum):
    KNOWLEDGE_GAP = "knowledge_gap"
    RULE_DEFECT = "rule_defect"
    RULE_CONFLICT_OR_UNCLEAR = "rule_conflict_or_unclear"
    NON_COMPLIANCE = "non_compliance"
    CASE_OR_KB_QUALITY = "case_or_kb_quality"
    APPLICABILITY_MISJUDGMENT = "applicability_misjudgment"
    TOOL_SCRIPT_DEFECT = "tool_script_defect"
    COST_REDUNDANCY = "cost_redundancy"
    CLEAN_PASS_CONTROL = "clean_pass_control"
    PROFILE_MISCONFIG = "profile_misconfig"
    ENTERPRISE_POLICY_MISCONFIG = "enterprise_policy_misconfig"
    ENTERPRISE_OUTPUT_SPEC_DEFECT = "enterprise_output_spec_defect"


class ImprovementLayer(StrEnum):
    GENERIC_SKILL = "generic_skill"
    ENTERPRISE_PROFILE = "enterprise_profile"
    ENTERPRISE_POLICY = "enterprise_policy"
    ENTERPRISE_OUTPUT = "enterprise_output"
    CASE_SOURCE_CONFIG = "case_source_config"
    BWD_KNOWLEDGE = "bwd_knowledge"


class ConfidenceLevel(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class PatternStatus(StrEnum):
    EMERGING = "emerging"
    PERSISTENT = "persistent"
    RISING = "rising"
    PROPOSED = "proposed"
    RELEASED_OBSERVING = "released_observing"
    RESOLVED = "resolved"
    NOT_IMPROVED = "not_improved"
    REGRESSED = "regressed"
    IGNORED = "ignored"


class ProposalStatus(StrEnum):
    DRAFT = "draft"
    S8A_BLOCKED = "s8a_blocked"
    NEEDS_SPEC_REVIEW = "NEEDS_SPEC_REVIEW"
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    S8B_VERIFIED = "s8b_verified"
    RELEASED = "released"


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class S8Stage(StrEnum):
    S8A = "s8a"
    S8B = "s8b"


class KbDocType(StrEnum):
    CASE = "case"
    KNOWLEDGE = "knowledge"
    PITFALL = "pitfall"


class KbSnapshotMemberType(StrEnum):
    CASE = "case"
    KNOWLEDGE = "knowledge"
    PITFALL = "pitfall"
    META_CROSS_LINKS = "meta_cross_links"


class KbGraphNodeType(StrEnum):
    CASE = "case"
    KNOWLEDGE = "knowledge"
    PITFALL = "pitfall"
    PROBLEM_PATTERN = "problem_pattern"
    CATEGORY = "category"
    TECH_ENTITY = "tech_entity"
    SCOPE = "scope"


class KbKnowledgeSubtype(StrEnum):
    PLAYBOOK = "playbook"
    SPEC = "spec"
    ERROR_CODE = "error_code"
    RULE_NOTE = "rule_note"


class KbPitfallSeverity(StrEnum):
    FAILED_ATTEMPT = "failed_attempt"
    FAKE_FIX_BAN = "fake_fix_ban"


class KbVocabNodeType(StrEnum):
    CATEGORY = "category"
    TECH_ENTITY = "tech_entity"
    SCOPE = "scope"


class KbScopeLevel(StrEnum):
    GLOBAL = "global"
    STACK_FAMILY = "stack_family"
    PRODUCT = "product"
    PROJECT = "project"


class KbItemStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    NEEDS_REVIEW = "needs_review"
    DEPRECATED = "deprecated"


class KbEdgeType(StrEnum):
    INSTANCE_OF = "INSTANCE_OF"
    HAS_PITFALL = "HAS_PITFALL"
    GUIDED_BY = "GUIDED_BY"
    INVOLVES_TECH = "INVOLVES_TECH"
    BELONGS_TO_CATEGORY = "BELONGS_TO_CATEGORY"
    SCOPED_TO = "SCOPED_TO"
    CONFLICTS_WITH = "CONFLICTS_WITH"
    SUPERSEDES = "SUPERSEDES"


class KbSnapshotType(StrEnum):
    CANDIDATE = "candidate"
    RELEASED = "released"
    ARCHIVED = "archived"


class KbSnapshotBuildStatus(StrEnum):
    BUILDING = "building"
    READY = "ready"
    FAILED = "failed"


class KbToolAction(StrEnum):
    LS = "ls"
    GREP = "grep"
    READ = "read"
    SEARCH = "search"
    GRAPH = "graph"
    WIKI_SEARCH = "wiki_search"


class WikiMigrationReviewStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    CONFLICT = "conflict"
    REJECTED = "rejected"


class WikiMigrationBatchStatus(StrEnum):
    IMPORTING = "importing"
    PENDING_SAMPLING = "pending_sampling"
    APPROVED = "approved"
    REJECTED_BELOW_THRESHOLD = "rejected_below_threshold"


class ReleaseKind(StrEnum):
    STANDARD = "standard"
    KB_COLD_START = "kb_cold_start"
    KB_EMERGENCY_DISABLE = "kb_emergency_disable"
    ROLLBACK = "rollback"


class ReleasePendingOperation(StrEnum):
    ACTIVATE = "activate"
    ROLLBACK = "rollback"


class ReleaseManualDecisionAction(StrEnum):
    COMPLETE_RELEASE = "complete_release"
    ROLLBACK_COMPENSATE = "rollback_compensate"


class ReleaseStatus(StrEnum):
    PENDING = "pending"
    KB_SWITCHED = "kb_switched"
    COMPLETED = "completed"
    ROLLED_BACK_AUTO = "rolled_back_auto"
    PENDING_MANUAL_CONFIRM = "PENDING_MANUAL_CONFIRM"
    ROLLED_BACK_MANUAL = "rolled_back_manual"
    FAILED = "failed"


class ReleaseAuditEventType(StrEnum):
    LOCK_ACQUIRED = "lock_acquired"
    KB_SWITCHED = "kb_switched"
    PLATFORM_A_ACTIVATED = "platform_a_activated"
    PLATFORM_A_TIMEOUT_QUERIED = "platform_a_timeout_queried"
    MANUAL_CONFIRM_PAUSED = "manual_confirm_paused"
    MANUAL_CONFIRM_DECIDED = "manual_confirm_decided"
    ROLLED_BACK_AUTO = "rolled_back_auto"
    ROLLBACK_STARTED = "rollback_started"
    COMPLETED = "completed"
    FAILED = "failed"
