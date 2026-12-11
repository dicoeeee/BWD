from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Request

from bwd.apps import bootstrap
from bwd.domains.workbench.facade import SkillRegistry
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.db import create_db_engine
from bwd.kernel.enums import EntryScenario
from bwd.kernel.settings import Settings
from bwd.kernel.skills import (
    BindingDefinition,
    BindingPatch,
    BindingView,
    RegistryId,
    SkillDefinition,
    SkillDetail,
    SkillPatch,
    SkillView,
)


def skill_routes(settings: Settings) -> APIRouter:
    engine = create_db_engine(settings)
    registry = SkillRegistry(engine, bootstrap.build_skill_path_check(settings))
    auth = bootstrap.build_auth(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()

    router = APIRouter(prefix="/api/v1/skills", lifespan=lifespan)

    def caller(request: Request) -> TrustedCallerIdentity:
        return auth.resolve_caller(request.headers)

    Identity = Annotated[TrustedCallerIdentity, Depends(caller)]

    @router.get("")
    def listing(who: Identity) -> list[SkillView]:
        return registry.listing(who)

    @router.post("")
    def create(who: Identity, body: SkillDefinition) -> SkillDefinition:
        return registry.create(who, body)

    @router.get("/resolve")
    def resolve(
        who: Identity,
        entry_scenario: EntryScenario,
        product_id: str | None = None,
        project_id: str | None = None,
        repo_id: str | None = None,
    ) -> BindingView:
        return registry.resolve(who, entry_scenario, product_id, project_id, repo_id)

    @router.get("/{skill_id}")
    def detail(who: Identity, skill_id: RegistryId) -> SkillDetail:
        return registry.detail(who, skill_id)

    @router.patch("/{skill_id}")
    def update(who: Identity, skill_id: RegistryId, body: SkillPatch) -> SkillView:
        return registry.update(who, skill_id, body)

    @router.get("/{skill_id}/bindings")
    def bindings(who: Identity, skill_id: RegistryId) -> tuple[BindingView, ...]:
        return registry.detail(who, skill_id).bindings

    @router.post("/{skill_id}/bindings")
    def create_binding(who: Identity, skill_id: RegistryId, body: BindingDefinition) -> BindingView:
        return registry.create_binding(who, skill_id, body)

    @router.patch("/{skill_id}/bindings/{binding_id}")
    def update_binding(
        who: Identity, skill_id: RegistryId, binding_id: RegistryId, body: BindingPatch
    ) -> BindingView:
        return registry.update_binding(who, skill_id, binding_id, body)

    return router
