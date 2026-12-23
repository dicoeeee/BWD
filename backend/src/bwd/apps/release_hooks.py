"""Coordinate peer domains through their public APIs in the release transaction."""

from sqlalchemy.orm import Session

from bwd.domains.release.facade import Candidate
from bwd.domains.workbench import facade as workbench
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import BwdError
from bwd.kernel.models import ImprovementProposal, Release
from bwd.kernel.settings import Settings


def candidate(
    proposals: workbench.Proposals,
    db: Session,
    who: TrustedCallerIdentity,
    receipt_id: str,
    lock: bool,
) -> Candidate:
    verified = proposals.lookup(who, receipt_id, admission=db, serialize=lock)
    for p in workbench.release_proposals(
        db, verified.skill_id, list(verified.proposal_ids), lock=lock
    ):
        proposals.check_receipt(db, p)
    return Candidate.model_validate(verified.model_dump(include=set(Candidate.model_fields)))


def visible(settings: Settings, db: Session, who: TrustedCallerIdentity, row: Release) -> bool:
    for key in row.proposal_ids:
        p = db.get(ImprovementProposal, key)
        try:
            if (
                not p
                or p.skill_id != row.skill_id
                or not workbench.proposal_view(db, settings, p, who)
            ):
                return False
        except (BwdError, ValueError, KeyError):
            return False
    return True


def notify(db: Session, row: Release) -> None:
    if row.skill_id is None or not row.proposal_ids:
        return
    if row.release_kind == "rollback":
        assert row.precondition_receipt_json
        workbench.revert_released(
            row.precondition_receipt_json["reverted_release_id"],
            row.proposal_ids,
            "s8b_verified",
            db=db,
        )
    else:
        assert row.activated_at
        # A crash after activation can outlive the original workbench transaction.
        # Do not overwrite a withdrawn proposal when replaying local completion.
        workbench.release_proposals(db, row.skill_id, row.proposal_ids, lock=True)
        workbench.mark_released(row.release_id, row.proposal_ids, row.activated_at, db=db)
