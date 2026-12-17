from bwd.kernel.errors import ForbiddenError
from bwd.ports.eval_service import (
    DatasetFreezeRequest,
    DatasetReleaseRecord,
    EvalHeatmapResponse,
    EvalRunStatusResponse,
    EvalSamplePatchRequest,
    EvalSampleUpsertRequest,
    EvalSampleVersionDetail,
    EvalSampleVersionRecord,
    EvalTriggerRequest,
    EvalTriggerResponse,
    SampleRef,
    SampleReproResult,
    SampleRouting,
    SampleTagQueryRequest,
    SampleTagQueryResponse,
    SampleWriteScope,
)


class EnterpriseEvalService:
    def list_sample_routing(self, refs: tuple[SampleRef, ...] | None = None) -> list[SampleRouting]:
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def query_samples(self, request: SampleTagQueryRequest) -> SampleTagQueryResponse:
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def list_dataset_releases(self) -> list[DatasetReleaseRecord]:
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def get_dataset_release(self, dataset_version: str) -> DatasetReleaseRecord:
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def upsert_sample(
        self,
        request: EvalSampleUpsertRequest,
        *,
        actor: SampleWriteScope | None = None,
        create_only: bool = False,
    ) -> EvalSampleVersionRecord:
        if actor is None:
            raise ForbiddenError("An authenticated sample writer is required")
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def patch_sample(
        self,
        sample_id: str,
        request: EvalSamplePatchRequest,
        *,
        actor: SampleWriteScope | None = None,
    ) -> EvalSampleVersionRecord:
        if actor is None:
            raise ForbiddenError("An authenticated sample writer is required")
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def get_sample_version(self, sample_id: str, sample_version: int) -> EvalSampleVersionDetail:
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def verify_sample_repro(self, sample_id: str, sample_version: int) -> SampleReproResult:
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def get_sample_heatmap(self) -> EvalHeatmapResponse:
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def freeze_dataset_release(self, request: DatasetFreezeRequest) -> DatasetReleaseRecord:
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def trigger_run(self, request: EvalTriggerRequest) -> EvalTriggerResponse:
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def get_run_status(self, run_uuid: str) -> EvalRunStatusResponse:
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def list_batch_runs(self, batch_run_id: str) -> list[EvalRunStatusResponse]:
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def cancel_run(self, run_uuid: str) -> EvalRunStatusResponse:
        raise NotImplementedError("EnterpriseEvalService is not configured")


class InternalEvalService(EnterpriseEvalService):
    """Reserved Stage 2b binding. Has no queue or database ownership yet."""
