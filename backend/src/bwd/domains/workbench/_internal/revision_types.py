from datetime import datetime

from pydantic import BaseModel, Field

from bwd.kernel.dtos import Sha256
from bwd.kernel.enums import ProposalStatus
from bwd.ports.common import Record
from bwd.ports.discussion_agent import DiscussionRef

from .discussion_types import TurnView


class DraftExpectation(Record):
    draft_sha256: Sha256
    base_version: str
    proposal_id: str | None
    revision: int = Field(ge=0)
    proposal_sha256: Sha256 | None
    s8a_receipt_id: str | None
    proposal_status: ProposalStatus | None


class AppliedRevision(BaseModel):
    proposal_id: str
    revision: int
    turn_id: str | None
    diff: str
    diff_sha256: str
    repo: str
    base: str
    paths: list[str]
    s8a_receipt_id: str | None
    initial_status: ProposalStatus
    actor: str | None
    created_at: datetime


class DraftPreview(BaseModel):
    title: str
    origin_kind: str
    origin_id: str
    week_key: str
    turn: TurnView
    expected: DraftExpectation | None
    current_diff: str | None
    current_proposal_id: str | None
    replacement_diff: str | None = None
    current_revision: int
    current_base: str
    changed_paths: list[str]
    can_apply: bool
    conflicts: list[str]
    applied: AppliedRevision | None
    applied_current_revision: int | None = None
    applied_current_status: ProposalStatus | None = None


class CandidateRevision(BaseModel):
    proposal_id: str
    revision: int | None
    diff_sha256: str
    base_version: str
    s8a_receipt_id: str
    approved_by: str | None
    approval_id: str | None


class DraftOrigin(BaseModel):
    turn_id: str
    question: str
    answer: str
    constraints: list[str]
    citations: list[DiscussionRef]
