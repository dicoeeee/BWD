from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import Engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from bwd.kernel import skill_queries
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.db import session_factory
from bwd.kernel.enums import EntryScenario
from bwd.kernel.errors import ConflictError, ForbiddenError, NotFoundError
from bwd.kernel.models.skills import Skill, SkillBinding
from bwd.kernel.skills import (
    SKILL_REGISTRY_LOCK,
    BindingConfig,
    BindingDefinition,
    BindingPatch,
    BindingView,
    SkillDefinition,
    SkillDetail,
    SkillPatch,
    SkillView,
    match_binding,
    runtime_environment,
)
from bwd.ports.skill_harness import SkillPathCheck


class SkillRegistry:
    def __init__(self, engine: Engine, check_paths: SkillPathCheck):
        self.sessions = session_factory(engine)
        self.reads = session_factory(engine.execution_options(isolation_level="REPEATABLE READ"))
        self.check_paths = check_paths

    @contextmanager
    def mutation(self, who: TrustedCallerIdentity) -> Iterator[Session]:
        if not who.is_bwd_reviewer:
            raise ForbiddenError("Reviewer required")
        try:
            with self.sessions.begin() as db:
                db.execute(select(func.pg_advisory_xact_lock(func.hashtext(SKILL_REGISTRY_LOCK))))
                yield db
        except IntegrityError as exc:
            raise ConflictError("Skill name, binding key or registry constraint conflicts") from exc
        except ValueError as exc:
            raise ConflictError(str(exc)) from exc

    @staticmethod
    def _detail(db: Session, who: TrustedCallerIdentity, key: str) -> SkillDetail:
        config = skill_queries.skill(db, key)
        if not who.can_read(config.access_scope):
            raise NotFoundError("Unknown Skill")
        rows = skill_queries.bindings(db, key, active=False)
        return SkillDetail(
            **config.model_dump(),
            is_bwd_reviewer=who.is_bwd_reviewer,
            allowed_products=tuple(sorted(who.allowed_products)),
            allowed_projects=tuple(sorted(who.allowed_projects)),
            bindings=tuple(b for b in rows if b.visible(who)),
        )

    def detail(self, who: TrustedCallerIdentity, key: str) -> SkillDetail:
        with self.reads() as db:
            return self._detail(db, who, key)

    def listing(self, who: TrustedCallerIdentity) -> list[SkillView]:
        with self.reads() as db:
            return [
                SkillView.model_validate(row)
                for row in db.scalars(select(Skill).order_by(Skill.skill_id))
                if who.can_read(row.access_scope)
            ]

    def resolve(
        self,
        who: TrustedCallerIdentity,
        entry: EntryScenario,
        product: str | None,
        project: str | None,
        repo: str | None,
    ) -> BindingView:
        if (product is not None and product not in who.allowed_products) or (
            project is not None and project not in who.allowed_projects
        ):
            raise NotFoundError("No visible binding")
        with self.reads() as db:
            row = match_binding(skill_queries.bindings(db), entry, product, project, repo)
            if row is None or not who.can_read(skill_queries.skill(db, row.skill_id).access_scope):
                raise NotFoundError("No visible binding")
            return row

    @staticmethod
    def check_binding(config: SkillView, binding: BindingConfig) -> None:
        if binding.status == "active" and (
            config.status != "active"
            or binding.entry_scenario not in config.supported_entry_scenarios
            or not binding.within(config.access_scope)
        ):
            raise ConflictError("Active binding exceeds Skill scope, supported entries or status")

    def create(self, who: TrustedCallerIdentity, config: SkillDefinition) -> SkillDefinition:
        with self.mutation(who) as db:
            self.check_paths(config)
            db.add(Skill(**config.model_dump(mode="json")))
        return config

    def update(self, who: TrustedCallerIdentity, key: str, patch: SkillPatch) -> SkillView:
        with self.mutation(who) as db:
            existing = skill_queries.skill(db, key)
            changes = patch.model_dump(mode="json", exclude_unset=True)
            config = SkillView.model_validate(existing.model_dump() | changes)
            runtime_environment(config.runtime_config_json)
            self.check_paths(config)
            for binding in skill_queries.bindings(db, key):
                self.check_binding(config, binding)
            row = db.get_one(Skill, key)
            for field, value in changes.items():
                setattr(row, field, value)
            row.updated_at = datetime.now(UTC)
        return config

    def create_binding(
        self, who: TrustedCallerIdentity, key: str, body: BindingDefinition
    ) -> BindingView:
        with self.mutation(who) as db:
            self.check_binding(skill_queries.skill(db, key), body)
            row = SkillBinding(skill_id=key, **body.model_dump(mode="json"))
            db.add(row)
            db.flush()
            return BindingView.model_validate(row)

    def update_binding(
        self, who: TrustedCallerIdentity, key: str, binding_id: str, patch: BindingPatch
    ) -> BindingView:
        with self.mutation(who) as db:
            row = db.get(SkillBinding, binding_id)
            if row is None or row.skill_id != key:
                raise NotFoundError("Unknown binding")
            if (
                "expected_updated_at" in patch.model_fields_set
                and patch.expected_updated_at != row.updated_at
            ):
                raise ConflictError("Binding changed. Refresh the binding before editing.")
            changes = patch.model_dump(
                mode="json", exclude_unset=True, exclude={"expected_updated_at"}
            )
            if not changes:
                return BindingView.model_validate(row)
            config = BindingConfig.model_validate(
                BindingConfig.model_validate(row).model_dump() | changes
            )
            self.check_binding(skill_queries.skill(db, key), config)
            for field, value in changes.items():
                setattr(row, field, value)
            row.updated_at = datetime.now(UTC)
            db.flush()
            return BindingView.model_validate(row)
