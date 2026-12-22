"""Revalidate frozen inputs when a discussion answer becomes formal review content."""

from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.domains.kb.facade import cited_item_in
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError, ForbiddenError, NotFoundError
from bwd.kernel.models import HealingRound, HealingTask

from .skill_scope import visible_pattern


def readable(
    db: Session,
    who: TrustedCallerIdentity,
    skill: str,
    context: dict[str, Any],
    target_readable: Callable[[str, list[str]], bool],
    proposal_readable: Callable[[str], bool],
) -> bool:
    if not all(who.can_read(s) for s in context["scopes"]):
        return False
    for key, original in context["tasks"].items():
        task = db.get(HealingTask, key)
        if (
            not who.can_read(original)
            or not task
            or task.skill_id != skill
            or not who.can_read(f"project:{task.product_id}/{task.project_id}")
        ):
            return False
    try:
        origin = context.get("origin", [])
        if origin and origin[0] == "pattern":
            visible_pattern(db, who, origin[1], skill)
        for repo, paths in context.get("targets", [[context["repo"], context["paths"]]]):
            if not target_readable(repo, paths):
                return False
        for key in context.get("review_patterns", []):
            visible_pattern(db, who, key, skill)
        if not all(proposal_readable(key) for key in context.get("proposals", [])):
            return False
        for key in context.get("raw_rounds", []):
            row = db.scalar(select(HealingRound).where(HealingRound.invocation_id == key))
            if (
                not row
                or row.case_access_records
                or db.get_one(HealingTask, row.healing_task_id).case_source_type != "unqueried"
            ):
                return False
        for citation in context["knowledge"]:
            repo, _, node = citation["node_ref"].partition(":")
            if not cited_item_in(
                db,
                who,
                repo,
                node,
                citation["snapshot_id"],
                citation["product"],
                citation["project"],
            ).agent_markdown:
                return False
    except (NotFoundError, ConflictError, ForbiddenError, ValueError):
        return False
    return True
