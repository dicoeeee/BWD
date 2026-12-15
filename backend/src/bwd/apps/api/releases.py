from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import cache

from fastapi import APIRouter, FastAPI, Request

from bwd.apps import bootstrap
from bwd.domains.release.facade import (
    Active,
    Eligibility,
    ManualConfirmation,
    Observation,
    Publish,
    Releases,
    ReleaseView,
    Rollback,
)
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.db import create_db_engine
from bwd.kernel.settings import Settings


def release_routes(settings: Settings) -> APIRouter:
    engine = create_db_engine(settings)
    external = create_db_engine(settings)

    @cache
    def releases() -> Releases:
        return bootstrap.build_releases(settings, engine, external)

    auth = bootstrap.build_auth(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()
            external.dispose()

    router = APIRouter(prefix="/api/v1/releases", lifespan=lifespan)

    def caller(request: Request) -> TrustedCallerIdentity:
        return auth.resolve_caller(request.headers)

    @router.get("")
    def timeline(request: Request, skill_id: str | None = None) -> list[ReleaseView]:
        return releases().listing(caller(request), skill_id)

    @router.get("/active")
    def active(request: Request, skill_id: str | None = None) -> Active:
        return releases().active(caller(request), skill_id)

    @router.get("/eligibility")
    def eligibility(request: Request, batch_run_id: str) -> Eligibility:
        return releases().eligibility(caller(request), batch_run_id)

    @router.get("/{release_id}")
    def detail(request: Request, release_id: str) -> ReleaseView:
        return releases().get(caller(request), release_id)

    @router.post("")
    def publish(request: Request, body: Publish) -> ReleaseView:
        return releases().publish(caller(request), body)

    @router.post("/{release_id}/rollback")
    def rollback(request: Request, release_id: str, body: Rollback | None = None) -> ReleaseView:
        return releases().rollback(caller(request), release_id, body or Rollback())

    @router.post("/{release_id}/resume")
    def resume(request: Request, release_id: str) -> ReleaseView:
        return releases().resume(caller(request), release_id)

    @router.post("/{release_id}/manual-confirm")
    def confirm(request: Request, release_id: str, body: ManualConfirmation) -> ReleaseView:
        return releases().confirm(caller(request), release_id, body)

    @router.get("/{release_id}/live-observation")
    def observation(request: Request, release_id: str) -> Observation:
        return releases().observation(caller(request), release_id)

    return router
