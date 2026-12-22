"""Hold only a per-reservation lease while the external S7 agent generates a Diff."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import ColumnElement, Engine, func, select
from sqlalchemy.orm import Session

from bwd.kernel.models import ImprovementProposal

FLAG = "pending_s7_generation"


def _key(proposal_id: str) -> ColumnElement[int]:
    return func.hashtextextended("bwd:s7-generation:" + proposal_id, 0)


@contextmanager
def lease(engine: Engine, key: str) -> Iterator[None]:
    with engine.connect() as conn:
        conn.execute(select(func.pg_advisory_lock(_key(key))))
        conn.commit()
        try:
            yield
        finally:
            conn.execute(select(func.pg_advisory_unlock(_key(key))))
            conn.commit()


def discard_orphans(db: Session, skill: str, own: str | None = None) -> None:
    rows = db.scalars(
        select(ImprovementProposal).where(
            ImprovementProposal.skill_id == skill,
            ImprovementProposal.status == "draft",
            ImprovementProposal.recommended_eval_tags.has_key(FLAG),
        )
    )
    for row in rows:
        if row.proposal_id != own and db.scalar(
            select(func.pg_try_advisory_xact_lock(_key(row.proposal_id)))
        ):
            db.delete(row)
    db.flush()
