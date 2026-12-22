from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from bwd.kernel.enums import DiscussionKind, DiscussionState
from bwd.ports.common import Record
from bwd.ports.discussion_agent import DiscussionRef

ActionId = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")]
Version = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
Text = Annotated[str, Field(min_length=1, max_length=6000, pattern=r"\S")]
DecisionKind = Literal["awaiting_evidence", "no_change", "external", "reopen"]
DECISIONS = {"awaiting_evidence", "no_change", "external", "reopen"}


class KbCitation(Record):
    snapshot_id: str = Field(min_length=1, max_length=160)
    node_ref: str = Field(min_length=1, max_length=256)
    product: str = Field(min_length=1, max_length=100)
    project: str = Field(min_length=1, max_length=100)


class Ask(Record):
    kind: Literal["question", "constraint", "draft"]
    text: Text
    client_id: ActionId
    expected_version: Version
    references: tuple[str, ...] = Field(default=(), max_length=12)
    knowledge: tuple[KbCitation, ...] = Field(default=(), max_length=5)


class Decide(Record):
    kind: DecisionKind
    text: Text
    owner: str | None = Field(default=None, max_length=200)
    client_id: ActionId
    expected_version: Version


class TurnView(BaseModel):
    draft_proposal_id: str | None = None
    model_name: str | None = None
    turn_id: str
    actor: str
    text: str
    kind: DiscussionKind
    state: DiscussionState
    created_at: datetime
    owner: str | None
    references: list[DiscussionRef]
    constraints: list[str]
    answer: str | None
    citations: list[str]
    diff: str | None
    repo: str
    base: str
    paths: list[str]
    continuity: str | None
    evidence_version: str
    error: str | None


class DecisionSummary(BaseModel):
    kind: DecisionKind
    text: str
    owner: str | None
    current: bool


class DiscussionView(BaseModel):
    discussion_id: str | None
    skill_id: str
    title: str
    related_patterns: list[str]
    projects: list[str]
    subject_kind: str
    subject_id: str
    week_key: str
    evidence_version: str
    adapter: str
    references: list[DiscussionRef]
    repo: str
    base: str
    paths: list[str]
    turns: list[TurnView]
    decision: DecisionSummary | None
