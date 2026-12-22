"""Immutable snapshots written in the same transaction as the live projection."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.enums import ProposalStatus
from bwd.kernel.models import (
    AttributionCard,
    HealingTask,
    ImprovementProposal,
    ProposalRevision,
    WorkbenchDiscussionTurn,
)
from bwd.kernel.settings import Settings

from . import proposal_scope, s8_checks
from .revision_types import AppliedRevision
from .skill_scope import authorized


def number(row: ImprovementProposal) -> int:
    return int(row.recommended_eval_tags.get("revision", 0))


def guard(db: Session, row: ImprovementProposal) -> dict[str, Any]:
    meta = row.recommended_eval_tags
    tasks = {
        key: f"project:{product}/{project}"
        for key, product, project in db.execute(
            select(HealingTask.healing_task_id, HealingTask.product_id, HealingTask.project_id)
            .join(AttributionCard)
            .where(AttributionCard.card_id.in_(meta.get("evidence_card_ids", [])))
        )
    }
    scopes = {
        authorized(db, row.skill_id, None).access_scope,
        *tasks.values(),
        *meta.get("target_scopes", {}).values(),
        *meta.get("file_scopes", []),
        *meta.get("candidate_scopes", []),
        *meta.get("rationale_scopes", []),
    }
    return dict(
        tasks=tasks,
        scopes=sorted(scopes),
        knowledge=[],
        repo=meta["target_repo"],
        paths=row.target_files,
        review_patterns=[row.pattern_id] if row.pattern_id else [],
        source_turns=meta.get("draft_source_turns", []),
    )


def record(
    db: Session,
    row: ImprovementProposal,
    actor: str | None,
    *,
    turn_id: str | None = None,
    request_digest: str | None = None,
) -> ProposalRevision:
    meta = row.recommended_eval_tags
    revision = number(row) + 1
    item = ProposalRevision(
        proposal_id=row.proposal_id,
        revision=revision,
        turn_id=turn_id,
        request_digest=request_digest,
        actor=actor,
        diff=row.git_diff_text,
        diff_sha256=s8_checks.sha(row.git_diff_text.encode()),
        target_repo=meta["target_repo"],
        base_version=meta["base_version"],
        target_files=list(row.target_files),
        s8a_receipt_id=row.s8a_receipt_id,
        initial_status=row.status,
        guard=guard(db, row),
    )
    row.recommended_eval_tags = meta | {"revision": revision}
    db.add(item)
    db.flush()
    return item


def remember_existing(db: Session, row: ImprovementProposal) -> None:
    if not number(row):
        record(db, row, None)


def visible(
    db: Session, cfg: Settings, who: TrustedCallerIdentity, skill: str, item: ProposalRevision
) -> bool:
    if not proposal_scope.context_visible(db, cfg, who, skill, item.guard):
        return False
    for key in item.guard.get("source_turns", []):
        source = db.get(WorkbenchDiscussionTurn, key)
        if not source or not proposal_scope.context_visible(db, cfg, who, skill, source.context):
            return False
    return True


def project(item: ProposalRevision) -> AppliedRevision:
    return AppliedRevision(
        proposal_id=item.proposal_id,
        revision=item.revision,
        turn_id=item.turn_id,
        diff=item.diff,
        diff_sha256=item.diff_sha256,
        repo=item.target_repo,
        base=item.base_version,
        paths=item.target_files,
        s8a_receipt_id=item.s8a_receipt_id,
        initial_status=ProposalStatus(item.initial_status),
        actor=item.actor,
        created_at=item.created_at,
    )


def history(
    db: Session, cfg: Settings, who: TrustedCallerIdentity, skill: str, key: str
) -> list[AppliedRevision]:
    revisions = db.scalars(
        select(ProposalRevision)
        .where(ProposalRevision.proposal_id == key)
        .order_by(ProposalRevision.revision.desc())
    )
    return [project(r) for r in revisions if visible(db, cfg, who, skill, r)]
