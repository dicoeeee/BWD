"""Release boundary. The request can constrain, but cannot supply evidence."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, StrictBool, model_validator
from sqlalchemy.orm import Session

from bwd.domains.evaluation.facade import Evaluation
from bwd.domains.kb.facade import KnowledgeBase, Retrieval
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.dtos import Sha256
from bwd.kernel.enums import (
    ReleaseAuditEventType,
    ReleaseKind,
    ReleaseManualDecisionAction,
    ReleasePendingOperation,
    ReleaseStatus,
)
from bwd.kernel.models import Release
from bwd.ports.common import Identifier, Record
from bwd.ports.platform_a import PlatformAActiveState, PlatformAPort


class Publish(Record):
    release_kind: Literal["standard", "kb_cold_start", "kb_emergency_disable"]
    skill_id: Identifier | None = None
    batch_run_id: Identifier | None = None
    proposal_ids: tuple[Identifier, ...] = ()
    expected_old_snapshot_id: Identifier | None = None
    target_snapshot_id: Identifier | None = None
    expected_old_skill_version: Identifier | None = None
    target_skill_version: Identifier | None = None
    target_generic_skill_sha256: Sha256 | None = None
    target_enterprise_bundle_sha256: Sha256 | None = None
    is_kb_only: StrictBool | None = None
    kb_changed: StrictBool | None = None
    wiki_batch_id: Identifier | None = None
    disabled_nodes: tuple[Identifier, ...] = ()

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.release_kind == "standard":
            if (
                not self.skill_id
                or not self.batch_run_id
                or not self.proposal_ids
                or len(set(self.proposal_ids)) != len(self.proposal_ids)
                or self.wiki_batch_id
                or self.disabled_nodes
            ):
                raise ValueError("Expected Skill, standard batch and unique approved proposals")
        else:
            if (
                self.skill_id
                or self.batch_run_id
                or self.proposal_ids
                or self.expected_old_skill_version
                or self.target_skill_version
                or self.target_generic_skill_sha256
                or self.target_enterprise_bundle_sha256
                or self.is_kb_only is False
                or self.kb_changed is False
                or not self.target_snapshot_id
                or self.expected_old_snapshot_id == self.target_snapshot_id
            ):
                raise ValueError("Expected a pure KB switch")
            cold = self.release_kind == "kb_cold_start"
            if (
                cold != bool(self.wiki_batch_id)
                or cold == bool(self.disabled_nodes)
                or not cold
                and not self.expected_old_snapshot_id
                or len(set(self.disabled_nodes)) != len(self.disabled_nodes)
            ):
                raise ValueError("Expected a Wiki batch or unique emergency targets")
        return self


class Rollback(Record):
    rollback_kb: StrictBool | None = None
    kb_compatible: StrictBool | None = None
    expected_snapshot_id: Identifier | None = None


class VerifiedPlatform(PlatformAActiveState):
    in_flight: StrictBool


class ManualConfirmation(Record):
    action: ReleaseManualDecisionAction
    verified_platform: VerifiedPlatform | None = None


class Candidate(Record):
    candidate_repo: str
    candidate_commit: str
    candidate_tag: str
    package_root: str
    candidate_snapshot_id: str | None
    skill_id: str
    generic_skill_sha256: str
    enterprise_bundle_sha256: str
    proposal_ids: list[str]


@dataclass(frozen=True)
class Services:
    platform: PlatformAPort
    evaluation: Evaluation
    kb: KnowledgeBase
    tools: Retrieval
    candidate: Callable[[Session, TrustedCallerIdentity, str, bool], Candidate]
    visible: Callable[[Session, TrustedCallerIdentity, Release], bool]
    notify: Callable[[Session, Release], None]
    min_lineages: int


class Eligibility(BaseModel):
    eligible: bool
    reasons: list[str]


class Event(BaseModel):
    event_id: int
    event_type: ReleaseAuditEventType
    detail_json: dict[str, Any]
    created_at: datetime


class ReleaseView(BaseModel):
    release_id: str
    release_kind: ReleaseKind
    skill_id: str | None
    batch_run_id: str | None
    status: ReleaseStatus
    pending_operation: ReleasePendingOperation | None
    proposal_ids: list[str]
    created_at: datetime
    created_by: str
    activated_at: datetime | None
    completed_at: datetime | None
    expected_old_snapshot_id: str | None
    expected_old_skill_version: str | None
    target_skill_version: str | None
    target_generic_skill_sha256: str | None
    target_enterprise_bundle_sha256: str | None
    target_snapshot_id: str
    precondition_receipt_json: dict[str, Any] | None
    kb_switch_receipt: dict[str, Any] | None
    platform_a_receipt: dict[str, Any] | None
    is_kb_only: bool
    manual_confirm_reason: str | None
    manual_decision_by: str | None
    manual_decision_action: ReleaseManualDecisionAction | None
    manual_decision_at: datetime | None
    rolled_back_to_release_id: str | None
    audit_events: list[Event] = []


class ActiveSkill(BaseModel):
    skill_id: str
    release_id: str | None
    platform_a_name: str
    live: PlatformAActiveState | None


class Active(BaseModel):
    snapshot_id: str | None
    skills: list[ActiveSkill]
