"""Select model history separately from the original grants needed to display it."""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from bwd.kernel.enums import DiscussionKind, DiscussionState
from bwd.kernel.models import WorkbenchDiscussion as Thread
from bwd.kernel.models import WorkbenchDiscussionTurn as Turn

from .discussion_types import DECISIONS, TurnView


def conditions(
    db: Session, skill: str, thread_id: str, family: Sequence[str], proposal_id: str | None
) -> Sequence[Turn]:
    origin = Turn.context["origin"]
    sources = [Thread.discussion_id == thread_id]
    if family:
        sources.append(
            and_(
                Thread.subject_kind == "pattern",
                Thread.subject_id.in_(family),
                origin[0].astext == "pattern",
            )
        )
    if proposal_id:
        sources.extend(
            [
                origin == ["proposal", proposal_id],
                and_(Thread.subject_kind == "proposal", Thread.subject_id == proposal_id),
            ]
        )
    return db.scalars(
        select(Turn)
        .join(Thread)
        .where(Thread.skill_id == skill, Turn.kind == "constraint", or_(*sources))
        .order_by(Turn.created_at, Turn.ordinal, Turn.turn_id)
    ).all()


def select_history(
    rows: Sequence[Turn], selected: list[dict[str, Any]]
) -> tuple[list[Turn], list[str], list[dict[str, Any]]]:
    def key(c: dict[str, Any]) -> tuple[str, str, str]:
        return c["product"], c["project"], c["node_ref"]

    latest = {}
    for row in rows:
        # Legacy contexts have no explicit search selection. Only the actual attached KB refs count.
        refs = {r.get("node_ref") for r in row.context["refs"] if r.get("snapshot_id")}
        choices = row.context.get(
            "selected_knowledge", [c for c in row.context["knowledge"] if c["node_ref"] in refs]
        )
        for c in choices:
            latest[key(c)] = c["snapshot_id"]
    for c in selected:
        latest[key(c)] = c["snapshot_id"]
    parents, human_only, inputs = [], [], list(selected)
    for row in rows:
        if row.kind in DECISIONS or (row.state == "interrupted" and row.kind != "constraint"):
            continue
        prior = row.context.get("prompt_knowledge", row.context["knowledge"])
        superseded = any(latest.get(key(c), c["snapshot_id"]) != c["snapshot_id"] for c in prior)
        if superseded and row.kind != "constraint":
            continue
        parents.append(row)
        if superseded:
            human_only.append(row.turn_id)
            continue
        for c in prior:
            if c not in inputs:
                inputs.append(c)
    return parents, human_only, inputs


def view_turn(row: Turn) -> TurnView:
    result = row.result or {}
    return TurnView(
        draft_proposal_id=row.context.get("formal_anchor", {}).get("proposal_id"),
        model_name=result.get("model_name"),
        turn_id=row.turn_id,
        actor=row.actor,
        text=row.text,
        kind=DiscussionKind(row.kind),
        state=DiscussionState(row.state),
        created_at=row.created_at,
        owner=row.owner,
        references=row.context["refs"],
        constraints=row.context.get("constraints", []),
        answer=result.get("answer"),
        citations=result.get("citations", []),
        diff=result.get("diff"),
        repo=row.context["repo"],
        base=row.context["base"],
        paths=row.context["paths"],
        continuity=result.get("continuity"),
        evidence_version=row.evidence_version,
        error=row.error,
    )
