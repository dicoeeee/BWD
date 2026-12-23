from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from functools import cache

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from pydantic import Field, ValidationInfo, field_validator
from sqlalchemy.orm import Session

from bwd.apps import bootstrap
from bwd.apps.candidate_rework import CandidateRework, ReworkOptions
from bwd.apps.s8_gate import bind_candidate, historical_coordinates
from bwd.domains.evaluation.facade import (
    BatchDetail,
    BatchInput,
    BatchManifest,
    Finding,
    FindingReview,
    PreviewRequest,
    PreviewResponse,
)
from bwd.domains.evaluation.facade import (
    BatchSubmit as CheckedBatch,
)
from bwd.domains.workbench.facade import Proposals, ReceiptRequest, ReturnRecord, ReturnRequest
from bwd.kernel.db import create_db_engine
from bwd.kernel.enums import EvalSampleStatus, FakeFixState, FindingSourceType
from bwd.kernel.errors import ConflictError, ForbiddenError
from bwd.kernel.settings import Settings
from bwd.ports.common import Record
from bwd.ports.eval_service import (
    DatasetFreezeRequest,
    DatasetReleaseRecord,
    EvalHeatmapResponse,
    EvalRunStatusResponse,
    EvalSamplePatchRequest,
    EvalSampleUpsertRequest,
    EvalSampleVersionRecord,
    EvalTriggerRequest,
    EvalTriggerResponse,
    SampleReproResult,
    SampleTagQueryRequest,
    SampleWriteScope,
)


class BatchSubmit(BatchInput):
    """Standard submissions resolve S8b identity and evidence on the server."""

    @field_validator("policy_migrations", mode="before")
    @classmethod
    def require_confirmation(cls, value: object, info: ValidationInfo) -> object:
        if info.data.get("is_standard_release") and isinstance(value, list):
            for item in value:
                if isinstance(item, dict) and item.get("confirmed") is not True:
                    raise ConflictError("Standard migrations require S8b confirmation")
        return value


class VerifyRepro(Record):
    sample_version: int = Field(ge=1)


class EvalDemoMode(Record):
    eval_fast_demo_mode: bool | None = None
    platform_a_mode: bootstrap.PlatformAMode | None = None


def eval_input_errors() -> Iterator[None]:
    try:
        yield
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(422, "Invalid evaluation input or mock bundle reference") from exc


def eval_routes(settings: Settings) -> APIRouter:
    engine = create_db_engine(settings)
    # A batch-ID transaction may hold a BWD connection while the legacy writer runs.
    service_engine = create_db_engine(settings)
    evaluation = bootstrap.build_evaluation(settings, engine=engine, service_engine=service_engine)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()
            service_engine.dispose()

    router = APIRouter(
        prefix="/api/v1", lifespan=lifespan, dependencies=[Depends(eval_input_errors)]
    )
    api = APIRouter(prefix="/eval")
    auth = bootstrap.build_auth(settings)

    def reviewer(request: Request) -> None:
        if not auth.resolve_caller(request.headers).is_bwd_reviewer:
            raise ForbiddenError("Reviewer required")

    @api.get("/samples")
    def list_samples(status: EvalSampleStatus | None = None) -> list[EvalSampleVersionRecord]:
        result = evaluation.service.query_samples(SampleTagQueryRequest(status=status))
        return list(result.deduped_samples)

    @api.get("/samples/heatmap")
    def sample_heatmap() -> EvalHeatmapResponse:
        return evaluation.service.get_sample_heatmap()

    @api.post("/samples/query")
    def preview_samples(body: PreviewRequest) -> PreviewResponse:
        return evaluation.preview_plan(body)

    def sample_actor(request: Request, source: str | None) -> SampleWriteScope:
        caller = auth.resolve_caller(request.headers)
        if source is not None:
            evaluation.check_source(caller, source)
        return SampleWriteScope(
            allowed_products=caller.allowed_products,
            allowed_projects=caller.allowed_projects,
            is_bwd_reviewer=caller.is_bwd_reviewer,
        )

    @api.post("/samples")
    def upsert_sample(
        body: EvalSampleUpsertRequest, request: Request, create_only: bool = False
    ) -> EvalSampleVersionRecord:
        return evaluation.service.upsert_sample(
            body, actor=sample_actor(request, body.source_task_id), create_only=create_only
        )

    @api.patch("/samples/{sample_id}")
    def patch_sample(
        sample_id: str, body: EvalSamplePatchRequest, request: Request
    ) -> EvalSampleVersionRecord:
        return evaluation.service.patch_sample(
            sample_id, body, actor=sample_actor(request, body.source_task_id)
        )

    @api.post("/samples/{sample_id}/verify-repro", dependencies=[Depends(reviewer)])
    def verify_repro(sample_id: str, body: VerifyRepro) -> SampleReproResult:
        return evaluation.service.verify_sample_repro(sample_id, body.sample_version)

    @api.get("/datasets")
    def list_datasets() -> list[DatasetReleaseRecord]:
        return evaluation.service.list_dataset_releases()

    @api.post("/datasets/freeze", dependencies=[Depends(reviewer)])
    def freeze_dataset(body: DatasetFreezeRequest) -> DatasetReleaseRecord:
        return evaluation.service.freeze_dataset_release(body)

    @api.post("/runs")
    def trigger_run(body: EvalTriggerRequest, request: Request) -> EvalTriggerResponse:
        def historical_download(manifest: BatchManifest) -> dict[str, str]:
            who = auth.resolve_caller(request.headers)
            receipt = workbench().lookup(who, manifest.s8b_receipt_id, historical_only=True)
            return historical_coordinates(manifest, receipt)

        return evaluation.trigger_run(
            body,
            historical_download=historical_download,
            admission=lambda db, m: workbench().permits_trial(
                db, auth.resolve_caller(request.headers), m.skill_id, m.s8b_receipt_id
            ),
        )

    @api.get("/runs/{run_uuid}")
    def get_run(run_uuid: str) -> EvalRunStatusResponse:
        return evaluation.run_status(run_uuid)

    @api.post("/runs/{run_uuid}/cancel", dependencies=[Depends(reviewer)])
    def cancel_run(run_uuid: str) -> EvalRunStatusResponse:
        return evaluation.run_status(run_uuid, cancel=True)

    @cache
    def workbench() -> Proposals:
        return bootstrap.build_proposals(settings, engine=engine)

    @api.post("/batches")
    def submit_batch(body: BatchSubmit, request: Request) -> BatchManifest:
        if body.is_standard_release or body.s8b_receipt_id or body.s8b_passed:
            who = auth.resolve_caller(request.headers)
            receipt = workbench().lookup(who, body.s8b_receipt_id, inspect_returned=True)
            checked = bind_candidate(body, receipt)

            def admit(db: Session) -> None:
                current = workbench().lookup(who, body.s8b_receipt_id, admission=db)
                if current != receipt:
                    raise ConflictError("S8b receipt changed during selection. Rerun S8")

            return evaluation.create_batch(
                checked,
                admit=admit,
                dispatch_admission=lambda db, m: workbench().permits_trial(
                    db, who, m.skill_id, m.s8b_receipt_id
                ),
            )
        else:
            checked = CheckedBatch.model_validate(body.model_dump(mode="json"))
        return evaluation.create_batch(checked)

    @api.get("/batches")
    def list_batches() -> list[BatchManifest]:
        return evaluation.list_batches()

    @api.get("/batches/{batch_run_id}")
    def get_batch(batch_run_id: str) -> BatchDetail:
        return evaluation.get_batch(batch_run_id)

    @api.get("/batches/{batch_run_id}/rework")
    def rework_options(batch_run_id: str, request: Request) -> ReworkOptions:
        return CandidateRework(evaluation, workbench()).options(
            auth.resolve_caller(request.headers), batch_run_id
        )

    @api.post("/batches/{batch_run_id}/retry")
    def retry_failed_batch(
        batch_run_id: str, body: ReceiptRequest, request: Request
    ) -> BatchManifest:
        return CandidateRework(evaluation, workbench()).repeat(
            auth.resolve_caller(request.headers), batch_run_id, body
        )

    @api.post("/batches/{batch_run_id}/return")
    def return_failed_batch(
        batch_run_id: str, body: ReturnRequest, request: Request
    ) -> ReturnRecord:
        return CandidateRework(evaluation, workbench()).withdraw(
            auth.resolve_caller(request.headers), batch_run_id, body
        )

    @api.get("/findings")
    def list_findings(
        request: Request,
        batch_run_id: str | None = None,
        state: FakeFixState | None = None,
        source_type: FindingSourceType | None = None,
    ) -> list[Finding]:
        caller = (
            None
            if source_type == FindingSourceType.EVAL_RUN
            else auth.resolve_caller(request.headers)
        )
        return evaluation.list_findings(batch_run_id, state, source_type, caller=caller)

    @api.post("/findings/{finding_id}/review")
    def review_finding(finding_id: str, body: FindingReview, request: Request) -> Finding:
        return evaluation.review_finding(finding_id, body, auth.resolve_caller(request.headers))

    router.include_router(api)
    if bootstrap.mock_faults_enabled(settings):

        @router.get("/dev/mock-faults")
        def read_mock_faults() -> EvalDemoMode:
            return EvalDemoMode(
                eval_fast_demo_mode=bootstrap.eval_demo_mode(evaluation.service)
                if settings.adapter_modes["eval_service"] == "mock"
                else None,
                platform_a_mode=bootstrap.platform_mode(settings),
            )

        @router.post("/dev/mock-faults", dependencies=[Depends(reviewer)])
        def set_mock_faults(body: EvalDemoMode) -> EvalDemoMode:
            if body.eval_fast_demo_mode is None and body.platform_a_mode is None:
                raise HTTPException(422, "Specify a mock control")
            if (
                body.eval_fast_demo_mode is not None
                and settings.adapter_modes["eval_service"] != "mock"
            ):
                raise HTTPException(422, "Mock evaluation is disabled")
            if body.platform_a_mode is not None:
                bootstrap.platform_mode(settings, body.platform_a_mode)
            if body.eval_fast_demo_mode is not None:
                bootstrap.eval_demo_mode(evaluation.service, body.eval_fast_demo_mode)
            return read_mock_faults()

    return router
