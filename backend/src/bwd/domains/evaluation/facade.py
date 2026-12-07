"""Public interface for the two-DB evaluation orchestration boundary."""

from sqlalchemy import Engine

from bwd.kernel.db import session_factory
from bwd.ports.eval_service import (
    EvalServicePort,
    EvalTriggerRequest,
    EvalTriggerResponse,
    SampleTagQueryResponse,
)

from ._internal import batches
from ._internal.manifests import BatchDetail, BatchManifest, BatchSubmit, PreviewRequest
from ._internal.selection import select_samples

__all__ = ["BatchDetail", "BatchManifest", "BatchSubmit", "Evaluation", "PreviewRequest"]


class Evaluation:
    def __init__(
        self, engine: Engine, service: EvalServicePort, cross_scenario_tag: str = "cross_scenario"
    ) -> None:
        self.service = service
        self._sessions = session_factory(engine)
        self._cross_tag = cross_scenario_tag

    def preview(self, request: PreviewRequest) -> SampleTagQueryResponse:
        result, _ = select_samples(self.service, request, self._cross_tag)
        return result

    def create_batch(self, request: BatchSubmit) -> BatchManifest:
        manifest = batches.persist(self._sessions, self.service, request, self._cross_tag)
        batches.dispatch(self.service, manifest)
        return manifest

    def trigger_run(self, request: EvalTriggerRequest) -> EvalTriggerResponse:
        return batches.trigger_run(self._sessions, self.service, request)

    def list_batches(self) -> list[BatchManifest]:
        with self._sessions() as db:
            return batches.list_manifests(db)

    def get_batch(self, batch_run_id: str) -> BatchDetail:
        with self._sessions() as db:
            manifest = batches.read(db, batch_run_id)
        return BatchDetail(
            **manifest.model_dump(mode="json"),
            runs=tuple(self.service.list_batch_runs(batch_run_id)),
        )
