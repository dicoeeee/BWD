from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import cache
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Query, Request

from bwd.apps import bootstrap
from bwd.domains.workbench import facade as wb
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.db import create_db_engine
from bwd.kernel.enums import DiscussionSubject
from bwd.kernel.errors import ConflictError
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

    router = APIRouter(prefix="/api/v1/workbench", lifespan=lifespan)
    auth = bootstrap.build_auth(settings)

    def caller(request: Request) -> TrustedCallerIdentity:
        return auth.resolve_caller(request.headers)

    Identity = Annotated[TrustedCallerIdentity, Depends(caller)]

    def scoped[T: wb.WorkbenchWrite](body: T, skill_id: str | None) -> T:
        if skill_id is None:
            return body
        if "skill_id" in body.model_fields_set and body.skill_id != skill_id:
            raise ConflictError("Conflicting Skill selectors")
        return body.model_copy(update={"skill_id": skill_id})

    @router.get("/overview/weekly")
    def weekly(
        who: Identity,
        week_key: wb.WeekKey | None = None,
        primary_category: str | None = None,
        release_id: str | None = None,
        skill_id: str = DEFAULT_SKILL,
    ) -> wb.Overview:
        return service.overview(who, week_key, primary_category, release_id, skill_id)

    @router.get("/patterns")
    def patterns(who: Identity, skill_id: str = DEFAULT_SKILL, q: str = "") -> list[wb.PatternView]:
        return service.list_patterns(who, skill_id, q)

    @router.get("/improvements")
    def improvements(
        who: Identity, skill_id: str = DEFAULT_SKILL, week_key: wb.WeekKey | None = None
    ) -> wb.ImprovementList:
        result = service.improvements.listing(who, skill_id, week_key)
        discussions().annotate_list(who, result)
        return result

    @cache
    def discussions() -> wb.Discussions:
        return bootstrap.build_discussions(settings, engine=engine)

    def dispatch(turn: wb.TurnView, thread_id: str | None) -> None:
        if turn.state in ("queued", "running") and thread_id:
            from kombu.exceptions import OperationalError

            from bwd.apps.worker.main import run_discussion

            try:
                run_discussion.apply_async(
                    args=(thread_id,), queue=settings.discussion_queue, retry=False
                )
            except OperationalError:
                # The committed row is the outbox. Beat and worker startup rediscover it.
                pass

    @router.get("/discussions/{subject_kind}/{subject_id}")
    def discussion(
        subject_kind: DiscussionSubject,
        subject_id: str,
        who: Identity,
        skill_id: str,
        week_key: wb.WeekKey | None = None,
    ) -> wb.DiscussionView:
        return discussions().get(who, skill_id, subject_kind, subject_id, week_key)

    @router.post("/discussions/{subject_kind}/{subject_id}/turns")
    def ask(
        subject_kind: DiscussionSubject,
        subject_id: str,
        who: Identity,
        body: wb.Ask,
        skill_id: str,
        week_key: wb.WeekKey | None = None,
    ) -> wb.TurnView:
        item = discussions().append(who, skill_id, subject_kind, subject_id, week_key, body)
        dispatch(item, discussions().thread_id(item.turn_id))
        return item

    @router.post("/discussions/{subject_kind}/{subject_id}/turns/{turn_id}/retry")
    def retry_turn(
        subject_kind: DiscussionSubject,
        subject_id: str,
        turn_id: str,
        who: Identity,
        skill_id: str,
        week_key: wb.WeekKey | None = None,
    ) -> wb.TurnView:
        item = discussions().retry(who, skill_id, subject_kind, subject_id, week_key, turn_id)
        dispatch(item, discussions().thread_id(item.turn_id))
        return item

    @router.post("/discussions/{subject_kind}/{subject_id}/decisions")
    def disposition(
        subject_kind: DiscussionSubject,
        subject_id: str,
        who: Identity,
        body: wb.Decide,
        skill_id: str,
        week_key: wb.WeekKey | None = None,
    ) -> wb.DiscussionView:
        discussions().append(who, skill_id, subject_kind, subject_id, week_key, body)
        return discussions().get(who, skill_id, subject_kind, subject_id, week_key)

    @router.get("/patterns/{pattern_id}/evidence")
    def evidence(
        pattern_id: str,
        who: Identity,
        skill_id: str = DEFAULT_SKILL,
        week_key: wb.WeekKey | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(20, ge=1, le=100),
    ) -> wb.EvidencePage:
        return service.improvements.evidence(who, skill_id, pattern_id, week_key, offset, limit)

    @router.get("/patterns/{pattern_id}/evidence/history")
    def evidence_history(
        pattern_id: str,
        who: Identity,
        skill_id: str = DEFAULT_SKILL,
        week_key: wb.WeekKey | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(20, ge=1, le=100),
    ) -> wb.EvidenceHistory:
        return service.improvements.archived(who, skill_id, pattern_id, week_key, offset, limit)

    @router.post("/patterns/{pattern_id}/evidence/{card_id}")
    def decide_evidence(
        pattern_id: str,
        card_id: str,
        body: wb.EvidenceDecision,
        who: Identity,
        skill_id: str | None = None,
    ) -> wb.TaskEvidence:
        return service.improvements.decide(who, pattern_id, card_id, scoped(body, skill_id))

    @router.post("/patterns/merge")
    def merge(body: wb.Merge, who: Identity, skill_id: str | None = None) -> wb.PatternView:
        return service.merge(who, scoped(body, skill_id))

    @router.patch("/patterns/{pattern_id}")
    def patch(
        pattern_id: str, body: wb.Patch, who: Identity, skill_id: str | None = None
    ) -> wb.PatternView:
        return service.patch(who, pattern_id, scoped(body, skill_id))

    @router.get("/audit-sample")
    def audit(
        who: Identity, week_key: wb.WeekKey | None = None, skill_id: str = DEFAULT_SKILL
    ) -> wb.AuditSample:
        return service.audit_sample(who, week_key, skill_id)

    @router.post("/audit-sample/{card_id}")
    def grade(
        card_id: str, body: wb.Grade, who: Identity, skill_id: str | None = None
    ) -> wb.AuditSample:
        return service.grade(who, card_id, scoped(body, skill_id))

    @router.get("/proposals")
    def list_proposals(
        who: Identity, week_key: wb.WeekKey | None = None, skill_id: str = DEFAULT_SKILL
    ) -> list[wb.ProposalView]:
        return queue().listing(who, week_key, skill_id)

    @router.post("/proposals")
    def create_proposal(
        who: Identity, body: wb.ManualProposal, skill_id: str | None = None
    ) -> wb.ProposalView:
        return queue().submit(who, scoped(body, skill_id))

    @router.post("/proposals/{proposal_id}/review")
    def review(
        who: Identity, proposal_id: str, body: wb.Review, skill_id: str | None = None
    ) -> wb.ProposalView:
        return queue().review(who, proposal_id, scoped(body, skill_id))

    @router.get("/drafts/{turn_id}")
    def preview_draft(turn_id: str, who: Identity, skill_id: str) -> wb.DraftPreview:
        return queue().drafts.preview(who, skill_id, turn_id)

    @router.post("/drafts/{turn_id}/apply")
    def apply_draft(
        turn_id: str, who: Identity, skill_id: str, body: wb.DraftExpectation
    ) -> wb.AppliedRevision:
        return queue().drafts.apply(who, skill_id, turn_id, body)

    @router.get("/proposals/{proposal_id}/drafts")
    def proposal_drafts(proposal_id: str, who: Identity, skill_id: str) -> list[wb.TurnView]:
        return queue().drafts.choices(who, skill_id, proposal_id)

    @router.get("/proposals/{proposal_id}/revisions")
    def revision_history(
        proposal_id: str, who: Identity, skill_id: str
    ) -> list[wb.AppliedRevision]:
        return queue().drafts.history(who, skill_id, proposal_id)

    @router.get("/s8b/receipts")
    def receipts(
        who: Identity, skill_id: str = DEFAULT_SKILL, include_returned: bool = False
    ) -> list[wb.Candidate]:
        return queue().receipts(who, skill_id, include_returned=include_returned)

    @router.post("/s8b/verify")
    def verify(who: Identity, body: wb.Verify, skill_id: str | None = None) -> wb.Candidate:
        chosen = scoped(body, skill_id)
        return queue().verify(
            who,
            chosen.proposal_ids,
            chosen.skill_id if "skill_id" in chosen.model_fields_set else None,
        )

    @router.get("/configs")
    def configs(who: Identity, skill_id: str = DEFAULT_SKILL) -> list[wb.ConfigFile]:
        return queue().configs(who, skill_id)

    @router.post("/pipeline/run")
    def pipeline(who: Identity, body: wb.PipelineRun, skill_id: str | None = None) -> wb.Overview:
        chosen = scoped(body, skill_id)
        service.run_week(chosen.week_key, chosen.skill_id, who)
        queue().generate(chosen.week_key, who, chosen.skill_id)
        return service.overview(who, chosen.week_key, skill_id=chosen.skill_id)

    return router
