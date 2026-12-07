"""Live display titles for original, snapshot-pinned pattern anchors."""

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from bwd.kernel.models.workbench import ProblemPattern


def pattern_titles(engine: Engine, ids: list[str]) -> dict[str, str]:
    if not ids:
        return {}
    with Session(engine) as db:
        return {
            key: title
            for key, title in db.execute(
                select(ProblemPattern.pattern_id, ProblemPattern.title).where(
                    ProblemPattern.pattern_id.in_(ids)
                )
            )
        }
