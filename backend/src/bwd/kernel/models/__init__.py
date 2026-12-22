"""Phase 1 mappings. Importing this package registers both ownership groups."""

from bwd.kernel.models.base import Base
from bwd.kernel.models.collector import (
    HealingRound,
    HealingTask,
    MrBackfillEvent,
    RoundAttempt,
    RoundClassification,
    SyncCursor,
)
from bwd.kernel.models.discussions import (
    ProposalRevision,
    WorkbenchDiscussion,
    WorkbenchDiscussionTurn,
)
from bwd.kernel.models.evaluation import EvalBatchManifest, EvalFakeFixFinding
from bwd.kernel.models.kb import (
    KbBlob,
    KbBlobEdge,
    KbNodeStats,
    KbSnapshot,
    KbSnapshotBlob,
    KbUsageLog,
    KbVocabSnapshot,
    KbWikiMigration,
    KbWikiMigrationBatch,
)
from bwd.kernel.models.legacy_eval import EvalDatasetRelease, EvalRun, EvalSample, EvalSampleVersion
from bwd.kernel.models.release import Release, ReleaseAuditEvent
from bwd.kernel.models.skills import Skill, SkillBinding
from bwd.kernel.models.workbench import (
    AttributionCard,
    ImprovementProposal,
    PatternEvidenceReview,
    ProblemPattern,
    S8CheckReceipt,
)

__all__ = [
    "WorkbenchDiscussion", "WorkbenchDiscussionTurn", "ProposalRevision",
    "AttributionCard",
    "Base",
    "EvalBatchManifest",
    "EvalDatasetRelease",
    "EvalFakeFixFinding",
    "EvalRun",
    "EvalSample",
    "EvalSampleVersion",
    "HealingRound",
    "HealingTask",
    "ImprovementProposal",
    "PatternEvidenceReview",
    "KbBlob",
    "KbBlobEdge",
    "KbNodeStats",
    "KbSnapshot",
    "KbSnapshotBlob",
    "KbUsageLog",
    "KbVocabSnapshot",
    "KbWikiMigration",
    "KbWikiMigrationBatch",
    "MrBackfillEvent",
    "ProblemPattern",
    "Release",
    "ReleaseAuditEvent",
    "RoundAttempt",
    "RoundClassification",
    "S8CheckReceipt",
    "Skill",
    "SkillBinding",
    "SyncCursor",
]
