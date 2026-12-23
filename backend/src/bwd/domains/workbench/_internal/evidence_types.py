from datetime import datetime

from pydantic import BaseModel, Field

from bwd.kernel.enums import (
    EvidenceVerdict,
    GateStatus,
    ImprovementLayer,
    PatternStatus,
    ProposalStatus,
)

from .discussion_types import DecisionSummary
from .views import WorkbenchWrite


class EvidenceRound(BaseModel):
    round_no: int
    invocation_id: str
    sections: dict[str, str]
    artifacts: dict[str, str]
    outer_status: str | None
    outer_run: str | None


class EvidenceDecision(WorkbenchWrite):
    expected_revision: int = Field(ge=0)
    expected_source: str = Field(pattern="^[0-9a-f]{64}$")
    round_no: int = Field(ge=1)
    verdict: EvidenceVerdict
    note: str = Field(min_length=1, max_length=1600, pattern=r"\S")


class EvidenceRecord(BaseModel):
    revision: int
    pattern_id: str
    verdict: EvidenceVerdict
    reviewed_by: str
    note: str
    source_version: str
    created_at: datetime
    judgement: str
    round: EvidenceRound


class ArchivedEvidence(EvidenceRecord):
    card_id: str
    task_id: str


class EvidenceHistory(BaseModel):
    skill_id: str
    pattern_id: str
    week_key: str | None
    offset: int
    total: int
    items: list[ArchivedEvidence]


class TaskEvidence(BaseModel):
    card_id: str
    task_id: str
    root_cause: str
    source_version: str
    revision: int
    verdict: EvidenceVerdict
    rounds: list[EvidenceRound]
    history: list[EvidenceRecord]


class EvidenceCounts(BaseModel):
    eligible_tasks: int = 0
    hits: int = 0
    supports: int = 0
    refutes: int = 0
    pending: int = 0


class EvidencePage(EvidenceCounts):
    skill_id: str
    pattern_id: str
    title: str
    week_key: str | None
    available_weeks: list[str]
    offset: int
    items: list[TaskEvidence]


class ProposalLink(BaseModel):
    evaluation_batch_id: str | None = None
    evaluation_status: GateStatus | None = None
    needs_rework: bool = False
    proposal_id: str
    title: str
    status: ProposalStatus
    target_repo: str


class ImprovementItem(EvidenceCounts):
    discussion_decision: DecisionSummary | None = None
    skill_id: str
    pattern_id: str | None
    title: str
    layer: ImprovementLayer
    status: PatternStatus | None
    release_id: str | None
    proposals: list[ProposalLink]
    affected_projects: list[str] = Field(default_factory=list)


class ImprovementList(BaseModel):
    week_key: str | None
    available_weeks: list[str]
    items: list[ImprovementItem]
