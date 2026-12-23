"""Return only the chosen revisions, leaving durable S8a/S8b proof intact."""

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from bwd.domains.evaluation.facade import FailureTrial
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import ImprovementProposal, ProposalRevision, S8CheckReceipt
from bwd.kernel.settings import Settings

from . import facts, lifecycle, proposal_scope, revision_store
from .proposal_types import Candidate
from .rework_types import (
    RepairProposal,
    ReturnRecord,
    ReturnRequest,
    RevisionPick,
    can_read_failures,
)
from .s8_runner import binding


def inputs(
    db: Session, cfg: Settings, who: TrustedCallerIdentity, c: Candidate, *, write: bool = False
) -> list[RepairProposal]:
    pins = {p.proposal_id: p for p in c.proposal_revisions}
    if set(pins) != set(c.proposal_ids):
        return []
    rows = []
    for key in sorted(c.proposal_ids):
        row = db.get(ImprovementProposal, key, with_for_update=write, populate_existing=True)
        if not row:
            raise NotFoundError("Unknown candidate input")
        projected = proposal_scope.require_view(db, cfg, row, who, write=write)
        pin = pins[key]
        if write and (
            row.status != "s8b_verified"
            or pin.diff_sha256 != projected.diff_sha256
            or pin.base_version != projected.base_version
            or pin.s8a_receipt_id != row.s8a_receipt_id
            or row.recommended_eval_tags.get("approved_s8a_receipt_id") != pin.s8a_receipt_id
            or (pin.revision is not None and pin.revision != projected.revision)
            or (
                pin.approval_id is not None
                and pin.approval_id
                != row.recommended_eval_tags.get("approval_record", {}).get("approval_id")
            )
        ):
            raise ConflictError("候选包含的正式修订或采纳回执已经变化，请刷新报告。")
        frozen = db.get(ProposalRevision, (key, pin.revision)) if pin.revision else None
        if frozen:
            if not revision_store.visible(db, cfg, who, c.skill_id, frozen):
                raise NotFoundError("Unknown candidate input")
            paths = frozen.target_files
        else:
            proof = db.get(S8CheckReceipt, pin.s8a_receipt_id)
            recorded = proof.check_summary_json if proof else {}
            paths = list(recorded.get("target_files", []))
            if not proposal_scope.context_visible(
                db,
                cfg,
                who,
                c.skill_id,
                dict(
                    repo=recorded.get("target_repo", projected.target_repo),
                    paths=paths,
                    scopes=[],
                    tasks={},
                    knowledge=[],
                ),
            ):
                raise NotFoundError("Unknown candidate input")
        rows.append(
            RepairProposal(
                proposal_id=key,
                revision=pin.revision,
                s8a_receipt_id=pin.s8a_receipt_id,
                title=projected.title,
                target_files=paths,
                week_key=projected.week_key,
            )
        )
    return rows


def apply(
    db: Session,
    cfg: Settings,
    who: TrustedCallerIdentity,
    receipt: S8CheckReceipt,
    c: Candidate,
    batch: str,
    body: ReturnRequest,
    failures: list[FailureTrial],
) -> ReturnRecord:
    facts.write_lock(db, cfg)
    rows = inputs(db, cfg, who, c, write=True)
    by_id = {
        p.proposal_id: RevisionPick.model_validate(
            p.model_dump(include=set(RevisionPick.model_fields))
        )
        for p in rows
    }
    selected = {p.proposal_id for p in body.proposals}
    if (
        not rows
        or len(selected) != len(body.proposals)
        or any(by_id.get(p.proposal_id) != p for p in body.proposals)
    ):
        raise ConflictError("待修提案与该候选的冻结修订不一致。")
    if not can_read_failures(db, who, failures):
        raise NotFoundError("Unknown evaluation evidence")
    record = ReturnRecord(
        receipt_id=c.receipt_id,
        batch_run_id=batch,
        actor=who.user_id,
        created_at=datetime.now(UTC),
        reason=body.reason,
        proposals=list(body.proposals),
        failures=failures,
    )
    guards = {}
    for key in c.proposal_ids:
        item = db.get_one(ImprovementProposal, key)
        revision_store.remember_existing(db, item)
        frozen = db.get_one(ProposalRevision, (key, revision_store.number(item)))
        guards[key] = [frozen.guard, revision_store.guard(db, item)]
    receipt.returned_for_rework_json = record.model_dump(mode="json") | {"input_guards": guards}
    for key in c.proposal_ids:
        row = db.get_one(ImprovementProposal, key)
        if key in selected:
            revision_store.remember_existing(db, row)
            meta = row.recommended_eval_tags
            row.recommended_eval_tags = {
                k: v
                for k, v in meta.items()
                if k not in ("approved_s8a_receipt_id", "approval_record", "draft_approval_guard")
            } | {
                "rework_origins": [*meta.get("rework_origins", []), c.receipt_id],
                "required_rework_diff": binding(row)["diff_sha256"],
            }
            row.status = "draft"
        else:
            row.status = "approved"
        lifecycle.reflect_status(db, row)
    return record
