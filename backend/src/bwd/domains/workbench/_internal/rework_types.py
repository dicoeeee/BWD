"""Coordinates and evidence that survive the return of an S8b candidate."""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session

from bwd.domains.evaluation.facade import FailureTrial
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.models import HealingTask, ProposalRevision, S8CheckReceipt, WorkbenchDiscussionTurn
from bwd.ports.common import Identifier, Record


class RevisionPick(Record):
    proposal_id: Identifier
    revision: int | None = Field(ge=0)
    s8a_receipt_id: Identifier


class ReceiptRequest(Record):
    s8b_receipt_id: Identifier


class ReturnRequest(ReceiptRequest):
    proposals: tuple[RevisionPick, ...] = Field(min_length=1, max_length=100)
    run_ids: tuple[Identifier, ...] = Field(min_length=1, max_length=100)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1600)]


class ReturnRecord(BaseModel):
    batch_run_id: str
    receipt_id: str
    actor: str
    created_at: datetime
    reason: str
    proposals: list[RevisionPick]
    failures: list[FailureTrial]


class RepairProposal(RevisionPick):
    title: str
    target_files: list[str]
    week_key: str


def can_read_failures(
    db: Session, who: TrustedCallerIdentity, failures: list[FailureTrial]
) -> bool:
    for item in failures:
        if not who.can_read(item.scope):
            return False
        if item.source_task_id:
            task = db.get(HealingTask, item.source_task_id)
            if (
                not task
                or not who.can_read(item.source_scope)
                or not who.can_read(f"project:{task.product_id}/{task.project_id}")
            ):
                return False
    return True


def origins(
    db: Session,
    ids: list[str],
    who: TrustedCallerIdentity,
    checked: frozenset[str],
    readable: Callable[[dict[str, Any], frozenset[str]], bool],
) -> list[ReturnRecord] | None:
    records = []
    for key in ids:
        receipt = db.get(S8CheckReceipt, key)
        if not receipt or not receipt.returned_for_rework_json:
            return None
        raw = receipt.returned_for_rework_json
        record = ReturnRecord.model_validate(raw)
        if not can_read_failures(db, who, record.failures):
            return None
        marker = "return:" + key
        if marker not in checked:
            seen = checked | {marker}
            guards = raw.get("input_guards")
            if guards is None:
                # An early recording is recoverable only from the exact stored revisions.
                guards = {}
                for pin in receipt.check_summary_json.get("proposal_revisions", []):
                    revision = (
                        db.get(ProposalRevision, (pin["proposal_id"], pin["revision"]))
                        if pin["revision"]
                        else None
                    )
                    if not revision or revision.diff_sha256 != pin["diff_sha256"]:
                        return None
                    guards[pin["proposal_id"]] = [revision.guard]
            if not guards or set(guards) != set(receipt.check_summary_json["proposal_ids"]):
                return None
            for proposal_id, inputs in guards.items():
                for guard in inputs:
                    if not readable(guard | {"proposals": [proposal_id]}, seen):
                        return None
                    for turn_id in guard.get("source_turns", []):
                        turn = db.get(WorkbenchDiscussionTurn, turn_id)
                        if not turn or not readable(turn.context, seen):
                            return None
        records.append(record)
    return records
