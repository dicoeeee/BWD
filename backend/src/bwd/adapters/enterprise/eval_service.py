from bwd.ports.eval_service import (
    DatasetFreezeRequest,
    DatasetReleaseRecord,
    EvalHeatmapResponse,
    EvalRunStatusResponse,
    EvalSampleUpsertRequest,
    EvalSampleVersionRecord,
    EvalTriggerRequest,
    EvalTriggerResponse,
    SampleReproResult,
    SampleTagQueryRequest,
    SampleTagQueryResponse,
)


class EnterpriseEvalService:
    def query_samples(self, request: SampleTagQueryRequest) -> SampleTagQueryResponse:
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def get_dataset_release(self, dataset_version: str) -> DatasetReleaseRecord:
        raise NotImplementedError("EnterpriseEvalService is not configured")

    def upsert_sample(self, request: EvalSampleUpsertRequest) -> EvalSampleVersionRecord:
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


class InternalEvalService(EnterpriseEvalService):
    """Reserved Stage 2b binding. Has no queue or database ownership yet."""
