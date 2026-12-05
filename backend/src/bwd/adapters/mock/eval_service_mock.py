"""Stage 1/2a single-writer mock. Every transaction is confined to legacy_eval."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import get_args
from uuid import uuid4

from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from bwd.adapters.mock import eval_evidence, eval_samples
from bwd.adapters.mock.bundles import bundle_digest
from bwd.adapters.mock.eval_evidence import EvalMode
from bwd.kernel.db import session_factory
from bwd.kernel.enums import EvalSampleStatus
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models.legacy_eval import EvalRun, EvalSample, EvalSampleVersion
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
from bwd.ports.storage import ObjectStoragePort


class EvalServiceMock:
    def __init__(
        self,
        engine: Engine,
        storage: ObjectStoragePort,
        initial_package: Path,
        bundle_dir: Path,
        concurrency: int,
    ) -> None:
        self._sessions = session_factory(engine)
        self.storage = storage
        self.initial_package = initial_package
        self.bundle_dir = bundle_dir.resolve()
        self.concurrency = concurrency
        self.mode: EvalMode = "normal"
        self.repro_failed = False

    @contextmanager
    def _transaction(self) -> Iterator[Session]:
        try:
            with self._sessions.begin() as session:
                session.execute(text("SET LOCAL search_path = legacy_eval"))
                yield session
        except IntegrityError as error:
            if getattr(error.orig, "sqlstate", None) == "23505":
                raise ConflictError("Legacy eval record already exists") from error
            raise

    def upsert_sample(self, request: EvalSampleUpsertRequest) -> EvalSampleVersionRecord:
        with self._transaction() as session:
            return eval_samples.upsert(session, request)

    def verify_sample_repro(self, sample_id: str, sample_version: int) -> SampleReproResult:
        with self._transaction() as session:
            return eval_samples.reproduce(session, sample_id, sample_version, self.repro_failed)

    def get_sample_heatmap(self) -> EvalHeatmapResponse:
        with self._transaction() as session:
            return eval_samples.heatmap(session)

    def freeze_dataset_release(self, request: DatasetFreezeRequest) -> DatasetReleaseRecord:
        with self._transaction() as session:
            return eval_samples.freeze(session, request)

    def get_dataset_release(self, dataset_version: str) -> DatasetReleaseRecord:
        with self._transaction() as session:
            return eval_samples.dataset(session, dataset_version)

    def query_samples(self, request: SampleTagQueryRequest) -> SampleTagQueryResponse:
        with self._transaction() as session:
            return eval_samples.query(session, request, self.concurrency)

    def _package(self, request: EvalTriggerRequest) -> Path:
        archive = request.skill_download_config.get("bundle_archive_path")
        if archive is None:
            return self.initial_package
        if not isinstance(archive, str) or not archive:
            raise ValueError("Expected a local mock bundle path")
        path = (self.bundle_dir / archive).resolve(strict=True)
        if not path.is_relative_to(self.bundle_dir):
            raise ValueError("Bundle must be inside the configured mock package directory")
        return path

    def trigger_run(self, request: EvalTriggerRequest) -> EvalTriggerResponse:
        key = request.idempotency_key or f"legacy:{request.legacy_eval_id}:{uuid4()}"
        digest = eval_samples.payload_sha(
            request.model_dump(mode="json", exclude={"idempotency_key"})
        )
        with self._transaction() as session:
            eval_samples.lock(session, f"run:{key}")
            run = session.scalar(select(EvalRun).where(EvalRun.idempotency_key == key))
            if run is not None:
                if run.request_payload_sha256 != digest:
                    raise ConflictError("Idempotency key already bound to a different payload")
                return EvalTriggerResponse(run_uuid=run.run_uuid, idempotency_key=key)
            sample = _version(session, request)
            if request.retry_of_uuid:
                _supersede(session, request)
            mode = self.mode
            if mode not in get_args(EvalMode):
                raise ValueError("Unknown eval fault")
            run = EvalRun(
                run_uuid=str(uuid4()),
                batch_run_id=request.batch_run_id,
                legacy_eval_id=request.legacy_eval_id,
                sample_id=sample.sample_id,
                sample_version=sample.sample_version,
                arm=request.arm,
                repeat_idx=request.repeat_idx,
                attempt_seq=request.attempt_seq,
                retry_of_uuid=request.retry_of_uuid,
                idempotency_key=key,
                request_payload_sha256=digest,
                execution_status="queued",
            )
            session.add(run)
            session.flush()
            eval_evidence.complete(
                run, sample, request, self.storage, bundle_digest(self._package(request)), mode
            )
            return EvalTriggerResponse(run_uuid=run.run_uuid, idempotency_key=key)

    def get_run_status(self, run_uuid: str) -> EvalRunStatusResponse:
        with self._transaction() as session:
            run = session.get(EvalRun, run_uuid)
            if not run:
                raise NotFoundError("Unknown eval run")
            return eval_evidence.status(run)


def _version(session: Session, request: EvalTriggerRequest) -> EvalSampleVersionRecord:
    key = request.sample_id or request.legacy_eval_id
    version = request.sample_version
    if request.legacy_eval_id and version is None:
        current = session.get(EvalSample, key)
        if not current:
            raise NotFoundError("Unknown legacy eval ID")
        version = current.current_version
    row = session.get(EvalSampleVersion, (key, version))
    if not row:
        raise NotFoundError("Unknown sample version")
    sample = eval_samples.record(row, EvalSampleStatus.ACTIVE)
    if request.product_id and sample.product_id != request.product_id:
        raise ConflictError("Sample product mismatch")
    return sample


def _supersede(session: Session, request: EvalTriggerRequest) -> None:
    previous = session.get(EvalRun, request.retry_of_uuid, with_for_update=True)
    fields = ("batch_run_id", "sample_id", "sample_version", "arm", "repeat_idx")
    if (
        not previous
        or not previous.is_effective_attempt
        or previous.execution_status != "infra_failed"
        or request.attempt_seq != previous.attempt_seq + 1
        or any(getattr(previous, key) != getattr(request, key) for key in fields)
    ):
        raise ConflictError("Retry must follow the effective infra failure for this trial")
    previous.is_effective_attempt = False
    session.flush()
