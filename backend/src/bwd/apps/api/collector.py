from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import cache
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from bwd.apps import bootstrap
from bwd.domains.collector.facade import Collector, DetailFilter, TaskDetail, TaskFilter, TaskPage
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.db import create_db_engine
from bwd.kernel.errors import ForbiddenError
from bwd.kernel.settings import Settings


class SyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SyncAccepted(BaseModel):
    status: Literal["accepted"] = "accepted"


def collector_routes(settings: Settings) -> APIRouter:
    engine = create_db_engine(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()

    router = APIRouter(prefix="/api/v1", lifespan=lifespan)
    auth = bootstrap.build_auth(settings)

    def caller(request: Request) -> TrustedCallerIdentity:
        return auth.resolve_caller(request.headers)

    def reviewer(identity: Annotated[TrustedCallerIdentity, Depends(caller)]) -> None:
        if not identity.is_bwd_reviewer:
            raise ForbiddenError("Reviewer required")

    @cache
    def collector() -> Collector:
        return bootstrap.build_collector(settings, engine=engine)

    @router.post("/collector/sync/ba", status_code=202, dependencies=[Depends(reviewer)])
    def trigger_sync(request: Request, body: SyncRequest | None = None) -> SyncAccepted:
        """Queue the global BA sync. Only BWD reviewers can trigger it."""
        if request.query_params:
            raise HTTPException(422, "BA sync accepts no parameters")
        from bwd.apps.worker.main import sync_ba

        sync_ba.delay()
        return SyncAccepted()

    @router.post("/collector/sync/mr-backfill", status_code=202, dependencies=[Depends(reviewer)])
    def trigger_mr_backfill(request: Request, body: SyncRequest | None = None) -> SyncAccepted:
        """Queue per-repository MR lifecycle and human diff collection."""
        if request.query_params:
            raise HTTPException(422, "MR backfill accepts no parameters")
        from bwd.apps.worker.main import sync_mr_backfill

        sync_mr_backfill.delay()
        return SyncAccepted()

    @router.get("/audit/tasks")
    def list_tasks(
        identity: Annotated[TrustedCallerIdentity, Depends(caller)],
        query: Annotated[TaskFilter, Query()],
    ) -> TaskPage:
        return collector().list_tasks(identity, query)

    @router.get("/audit/tasks/{healing_task_id}")
    def get_task(
        healing_task_id: str,
        identity: Annotated[TrustedCallerIdentity, Depends(caller)],
        query: Annotated[DetailFilter, Query()],
    ) -> TaskDetail:
        return collector().get_task(identity, healing_task_id, query)

    return router
