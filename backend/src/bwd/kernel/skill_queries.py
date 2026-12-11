"""Read the public Skill registry without depending on a domain or external port."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.kernel.errors import NotFoundError
from bwd.kernel.models.skills import Skill, SkillBinding
from bwd.kernel.skills import BindingView, SkillView


def skill(db: Session, key: str) -> SkillView:
    row = db.get(Skill, key)
    if row is None:
        raise NotFoundError("Unknown Skill")
    return SkillView.model_validate(row)


def bindings(db: Session, key: str | None = None, *, active: bool = True) -> list[BindingView]:
    query = select(SkillBinding).order_by(SkillBinding.binding_id)
    if key is not None:
        query = query.where(SkillBinding.skill_id == key)
    if active:
        query = query.where(SkillBinding.status == "active")
    return [BindingView.model_validate(row) for row in db.scalars(query)]
