"""Serialize each external enqueue with candidate withdrawal, preserving recorded trials."""

from collections.abc import Callable

from sqlalchemy.orm import Session, sessionmaker

from bwd.kernel.errors import ConflictError
from bwd.ports.eval_service import EvalServicePort, EvalTriggerRequest, EvalTriggerResponse

from .manifests import BatchManifest

type DispatchAdmission = Callable[[Session, BatchManifest], bool]


def trigger(
    sessions: sessionmaker[Session],
    service: EvalServicePort,
    manifest: BatchManifest,
    request: EvalTriggerRequest,
    admission: DispatchAdmission | None,
) -> EvalTriggerResponse:
    if admission is None or not manifest.is_standard_release:
        return service.trigger_run(request)
    with sessions.begin() as db:
        if admission(db, manifest):
            # The shared receipt lock covers enqueue/ack only, never a trial's execution.
            return service.trigger_run(request)
        if request.idempotency_key is None:
            raise ConflictError("历史执行缺少可验证的请求标识。")
        for row in service.list_batch_runs(manifest.batch_run_id):
            if (row.sample_id, row.sample_version, row.arm, row.repeat_idx, row.attempt_seq) == (
                request.sample_id,
                request.sample_version,
                request.arm,
                request.repeat_idx,
                request.attempt_seq,
            ):
                return EvalTriggerResponse(
                    run_uuid=row.run_uuid, idempotency_key=request.idempotency_key
                )
        raise ConflictError("该候选已退回或 Skill 已归档，历史批次只能查询已有执行。")
