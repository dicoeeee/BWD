"""Bind a draft request to the formal content that existed when the reviewer sent it."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.domains.kb.facade import cited_item_in
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError
from bwd.kernel.models import ImprovementProposal, KbSnapshot
from bwd.kernel.settings import Settings

from . import proposal_scope
from .discussion_material import Subject, digest
from .discussion_types import KbCitation
from .revision_types import DraftExpectation
from .s8_checks import sha


class AmbiguousTarget(ConflictError):
    pass


def target(
    db: Session,
    cfg: Settings,
    who: TrustedCallerIdentity,
    s: Subject,
    *,
    preferred: str | None = None,
) -> ImprovementProposal | None:
    row: ImprovementProposal | None
    if s.origin[0] == "proposal":
        row = db.get_one(ImprovementProposal, s.origin[1])
    else:
        possible = db.scalars(
            select(ImprovementProposal)
            .where(
                ImprovementProposal.skill_id == s.skill,
                ImprovementProposal.pattern_id.in_(s.family),
                ImprovementProposal.status != "rejected",
                (ImprovementProposal.week_key == s.week)
                | (ImprovementProposal.status != "released"),
            )
            .order_by(ImprovementProposal.proposal_id)
        ).all()
        row = next((p for p in possible if p.proposal_id == preferred), None)
        if row is None and len(possible) > 1:
            for candidate in possible:
                proposal_scope.require_view(db, cfg, candidate, who)
            raise AmbiguousTarget("该问题有多个关联方案，请从需修改的具体方案进入研判。")
        row = row or (possible[0] if possible else None)
    if row:
        proposal_scope.require_view(db, cfg, row, who)
    return row


def anchor(row: ImprovementProposal | None) -> dict[str, object]:
    if not row:
        return dict(
            proposal_id=None,
            revision=0,
            proposal_sha256=None,
            s8a_receipt_id=None,
            proposal_status=None,
        )
    return dict(
        proposal_id=row.proposal_id,
        revision=row.recommended_eval_tags.get("revision", 0),
        proposal_sha256=sha(row.git_diff_text.encode()),
        s8a_receipt_id=row.s8a_receipt_id,
        proposal_status=row.status,
    )


def expectation(record: dict[str, object], base: str, patch_hash: str) -> DraftExpectation:
    return DraftExpectation.model_validate(dict(record, base_version=base, draft_sha256=patch_hash))


def knowledge_versions(
    db: Session, who: TrustedCallerIdentity, citations: list[KbCitation], *, current: bool = True
) -> list[str]:
    if not citations:
        return []
    active = db.scalar(select(KbSnapshot.snapshot_id).where(KbSnapshot.is_active_release))
    if not active:
        return []
    versions = []
    for c in citations:
        repo, _, node = c.node_ref.partition(":")
        item = cited_item_in(
            db, who, repo, node, active if current else c.snapshot_id, c.product, c.project
        )
        versions.append(digest([c.node_ref, item.blob_sha, item.agent_markdown]))
    return versions
