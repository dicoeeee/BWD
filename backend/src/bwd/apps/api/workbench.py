from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import cache
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Request

from bwd.apps import bootstrap
from bwd.domains.workbench import facade as wb
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.db import create_db_engine
from bwd.kernel.errors import ForbiddenError
from bwd.kernel.settings import Settings
from bwd.kernel.skills import DEFAULT_SKILL


def workbench_routes(settings: Settings) -> APIRouter:
    engine = create_db_engine(settings)
    service = bootstrap.build_workbench(settings, engine=engine)

    @cache
    def queue() -> wb.Proposals:
        return bootstrap.build_proposals(settings, engine=engine)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()

    def default_skill(skill_id: str = DEFAULT_SKILL) -> None:
        wb.require_default_skill(skill_id)

    router = APIRouter(
        prefix="/api/v1/workbench", lifespan=lifespan, dependencies=[Depends(default_skill)]
    )
    auth = bootstrap.build_auth(settings)

    def caller(request: Request) -> TrustedCallerIdentity:
        return auth.resolve_caller(request.headers)

    Identity = Annotated[TrustedCallerIdentity, Depends(caller)]

    @router.get("/overview/weekly")
    def weekly(
        who: Identity,
        week_key: wb.WeekKey | None = None,
        primary_category: str | None = None,
        release_id: str | None = None,
    ) -> wb.Overview:
        return service.overview(who, week_key, primary_category, release_id)

    @router.get("/patterns")
    def patterns(who: Identity) -> list[wb.PatternView]:
        return service.list_patterns()

    @router.post("/patterns/merge")
    def merge(body: wb.Merge, who: Identity) -> wb.PatternView:
        return service.merge(who, body)

    @router.patch("/patterns/{pattern_id}")
    def patch(pattern_id: str, body: wb.Patch, who: Identity) -> wb.PatternView:
        return service.patch(who, pattern_id, body)

    @router.get("/audit-sample")
    def audit(who: Identity, week_key: wb.WeekKey | None = None) -> wb.AuditSample:
        return service.audit_sample(who, week_key)

    @router.post("/audit-sample/{card_id}")
    def grade(card_id: str, body: wb.Grade, who: Identity) -> wb.AuditSample:
        return service.grade(who, card_id, body)

    @router.get("/proposals")
    def list_proposals(who: Identity, week_key: wb.WeekKey | None = None) -> list[wb.ProposalView]:
        return queue().listing(who, week_key)

    @router.post("/proposals")
    def create_proposal(who: Identity, body: wb.ManualProposal) -> wb.ProposalView:
        return queue().submit(who, body)

    @router.post("/proposals/{proposal_id}/review")
    def review(who: Identity, proposal_id: str, body: wb.Review) -> wb.ProposalView:
        return queue().review(who, proposal_id, body)

    @router.get("/s8b/receipts")
    def receipts(who: Identity) -> list[wb.Candidate]:
        return queue().receipts(who)

    @router.post("/s8b/verify")
    def verify(who: Identity, body: wb.Verify) -> wb.Candidate:
        return queue().verify(who, body.proposal_ids)

    @router.get("/configs")
    def configs(who: Identity) -> list[wb.ConfigFile]:
        return queue().configs(who)

    @router.post("/pipeline/run")
    def pipeline(who: Identity, body: wb.PipelineRun) -> wb.Overview:
        if not who.is_bwd_reviewer:
            raise ForbiddenError("Reviewer required")
        service.run_week(body.week_key)
        queue().generate(body.week_key, who)
        return service.overview(who, body.week_key)

    return router
