"""Resolve trusted registry ownership before accessing workbench facts or repositories."""

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from bwd.kernel import skill_queries
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import AttributionCard, ProblemPattern
from bwd.kernel.skills import SKILL_REGISTRY_LOCK, SkillView

from . import facts, patterns
from .views import PatternView


def authorized(
    db: Session, key: str, who: TrustedCallerIdentity | None, *, active: bool = False
) -> SkillView:
    if active:
        db.execute(select(func.pg_advisory_xact_lock_shared(func.hashtext(SKILL_REGISTRY_LOCK))))
    skill = skill_queries.skill(db, key)
    if who is not None and not who.can_read(skill.access_scope):
        raise NotFoundError("Unknown Skill")
    if active and skill.status != "active":
        raise ConflictError("Archived Skill is not active")
    return skill


def visible_catalog(
    db: Session, skill_id: str, who: TrustedCallerIdentity | None
) -> dict[str, ProblemPattern]:
    authorized(db, skill_id, who)
    library = patterns.library(db, skill_id)
    if who is None or not library:
        return library
    # Stored scores and survivor titles roll up the full merge family. Do not disclose
    # them to a caller who lacks access to an alias's evidence.
    hidden = db.scalars(
        select(AttributionCard.pattern_id)
        .where(
            AttributionCard.pattern_id.in_(library),
            AttributionCard.healing_task_id.not_in(facts.scoped_tasks(who, skill_id)),
        )
        .distinct()
    )
    roots = {patterns.survivor(library, key) for key in hidden if key}
    return {
        key: row for key, row in library.items() if patterns.survivor(library, key) not in roots
    }


def visible_pattern(
    db: Session, who: TrustedCallerIdentity, key: str, requested: str | None
) -> ProblemPattern:
    row = db.get(ProblemPattern, key)
    if row is None or key not in visible_catalog(db, row.skill_id, who):
        raise NotFoundError("Unknown pattern")
    if requested is not None and row.skill_id != requested:
        raise ConflictError("Pattern belongs to another Skill")
    return row


def pattern_summaries(
    engine: Engine, ids: list[str], *, caller: TrustedCallerIdentity
) -> dict[str, PatternView]:
    summaries: dict[str, PatternView] = {}
    requested = set(ids)
    if not requested:
        return summaries
    with Session(engine.execution_options(isolation_level="REPEATABLE READ")) as db:
        owners = (
            select(ProblemPattern.skill_id)
            .distinct()
            .where(ProblemPattern.pattern_id.in_(requested))
        )
        for skill_id in db.scalars(owners):
            try:
                catalog = visible_catalog(db, skill_id, caller)
            except (NotFoundError, ConflictError):
                # Hidden Skills or broken merge chains keep the original snapshot anchor.
                continue
            for key in catalog.keys() & requested:
                summaries[key] = PatternView.model_validate(
                    catalog[patterns.survivor(catalog, key)]
                )
    return summaries
