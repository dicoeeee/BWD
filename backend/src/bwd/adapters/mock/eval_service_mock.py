"""Stage 1/2a single-writer mock. Every transaction is confined to legacy_eval."""

import re
from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import get_args
from uuid import uuid4

from sqlalchemy import Engine, and_, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from bwd.adapters.mock import eval_evidence, eval_sample_history, eval_sample_routing, eval_samples
from bwd.adapters.mock.bundles import bundle_digest, tagged_digest
from bwd.adapters.mock.eval_evidence import EvalMode
from bwd.adapters.mock.eval_inputs import bind_run_artifact, execution_input
from bwd.kernel.db import session_factory
from bwd.kernel.enums import EvalSampleStatus
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models.legacy_eval import EvalRun, EvalSample, EvalSampleVersion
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
from bwd.ports.kb_git import KbGitPort
from bwd.ports.storage import ObjectStoragePort


class EvalServiceMock:
    # Optional local benchmark replay, keyed by the package actually checked out by the host.
    package_durations: Mapping[str, int] = {}

    def __init__(
        self,
        engine: Engine,
        storage: ObjectStoragePort,
        initial_package: Path,
        bundle_dir: Path,
        concurrency: int,
        cross_scenario_tag: str = "cross_scenario",
        candidate_git: KbGitPort | None = None,
        candidate_repos: Collection[str] = (),
    ) -> None:
        self.candidate_git = candidate_git
        self.candidate_repos = frozenset(candidate_repos)
        self._sessions = session_factory(engine)
        self.storage = storage
        self.initial_package = initial_package
        self.fixtures = initial_package.parent
        self.bundle_dir = bundle_dir.resolve()
        self.concurrency = concurrency
        self.cross_scenario_tag = cross_scenario_tag
        self.mode: EvalMode = "normal"
        self.repro_failed = False
        self.fast_demo_mode = False
        # Demo evidence is content-addressed and reused across identical synthetic trials.
        self._tagged_digest = lru_cache(maxsize=32)(self._read_tagged_digest)
        self._put_demo_evidence = lru_cache(maxsize=64)(storage.put_bytes)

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

    def upsert_sample(
        self,
        request: EvalSampleUpsertRequest,
        *,
        actor: SampleWriteScope | None = None,
        create_only: bool = False,
    ) -> EvalSampleVersionRecord:
        with self._transaction() as session:
            return eval_sample_history.upsert(
                session, request, self.storage, self.fixtures, actor, create_only=create_only
            )

    def patch_sample(
        self,
        sample_id: str,
        request: EvalSamplePatchRequest,
        *,
        actor: SampleWriteScope | None = None,
    ) -> EvalSampleVersionRecord:
        with self._transaction() as session:
            return eval_sample_history.patch(
                session, sample_id, request, self.storage, self.fixtures, actor
            )

    def get_sample_version(self, sample_id: str, sample_version: int) -> EvalSampleVersionDetail:
        with self._transaction() as session:
            owner = session.get(EvalSample, sample_id, with_for_update={"read": True})
            if owner is None:
                raise NotFoundError("Unknown sample")
            source = eval_sample_history.source_task_id(session, owner)
            return eval_samples.version_detail(
                session, owner, sample_version, source, self.storage, self.fixtures
            )

    def verify_sample_repro(self, sample_id: str, sample_version: int) -> SampleReproResult:
        with self._transaction() as session:
            return eval_samples.reproduce(
                session,
                sample_id,
                sample_version,
                self.repro_failed,
                self.storage,
                self.fixtures,
            )

    def get_sample_heatmap(self) -> EvalHeatmapResponse:
        with self._transaction() as session:
            return eval_samples.heatmap(session)

    def freeze_dataset_release(self, request: DatasetFreezeRequest) -> DatasetReleaseRecord:
        with self._transaction() as session:
            return eval_samples.freeze(session, request, self.storage, self.fixtures)

    def list_dataset_releases(self) -> list[DatasetReleaseRecord]:
        with self._transaction() as session:
            return eval_samples.datasets(session)

    def get_dataset_release(self, dataset_version: str) -> DatasetReleaseRecord:
        with self._transaction() as session:
            return eval_samples.dataset(session, dataset_version)

    def list_sample_routing(self, refs: tuple[SampleRef, ...] | None = None) -> list[SampleRouting]:
        with self._transaction() as session:
            return eval_sample_routing.list_routing(session, refs)

    def query_samples(self, request: SampleTagQueryRequest) -> SampleTagQueryResponse:
        request = request.resolve_release_rules(self.cross_scenario_tag)
        with self._transaction() as session:
            return eval_samples.query(session, request, self.concurrency)

    def _read_tagged_digest(self, repo: str, commit: str, root: str) -> str:
        if self.candidate_git is None:
            raise ConflictError("Missing candidate repository")
        return tagged_digest(self.candidate_git, repo, commit, root)

    def _package_digest(self, request: EvalTriggerRequest) -> str:
        cfg = request.skill_download_config
        if cfg.keys().isdisjoint(
            {"candidate_tag", "candidate_repo", "candidate_commit", "package_root"}
        ):
            return bundle_digest(self._package(request))
        repo, tag = cfg.get("candidate_repo"), cfg.get("candidate_tag")
        root, commit = cfg.get("package_root"), cfg.get("candidate_commit")
        if (
            not self.candidate_git
            or not isinstance(repo, str)
            or repo not in self.candidate_repos
            or not isinstance(tag, str)
            or not re.fullmatch(r"candidate-[A-Za-z0-9_-]+", tag)
            or not isinstance(commit, str)
            or not isinstance(root, str)
            or "bundle_archive_path" in cfg
        ):
            raise ConflictError("Invalid candidate package coordinates")
        try:
            if self.candidate_git.resolve_commit(repo, "refs/tags/" + tag) != commit:
                raise ConflictError("Candidate tag no longer identifies the verified commit")
            return self._tagged_digest(repo, commit, root)
        except (ValueError, NotFoundError) as exc:
            raise ConflictError("Invalid tagged candidate package") from exc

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
            source = _version(session, request)
            sample = execution_input(session, self.storage, source, request.batch_run_id)
            digest_actual = self._package_digest(request)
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
            duration = self.package_durations.get(digest_actual)
            if duration is not None:
                sample = sample.model_copy(update={"avg_duration_min": duration / 60})
            eval_evidence.complete(
                run,
                sample,
                request,
                self._put_demo_evidence if self.fast_demo_mode else self.storage.put_bytes,
                digest_actual,
                mode,
                self.fast_demo_mode,
                (self.fixtures / "eval_inputs/enterprise_output_spec.json").read_bytes(),
            )
            if sample.problem_input_uri != source.problem_input_uri:
                run.artifacts_uri = bind_run_artifact(
                    self.storage, source, sample, run.artifacts_uri
                )
            return EvalTriggerResponse(run_uuid=run.run_uuid, idempotency_key=key)

    def get_run_status(self, run_uuid: str) -> EvalRunStatusResponse:
        with self._transaction() as session:
            run = session.get(EvalRun, run_uuid)
            if not run:
                raise NotFoundError("Unknown eval run")
            return eval_evidence.status(run)

    def list_batch_runs(self, batch_run_id: str) -> list[EvalRunStatusResponse]:
        stmt = (
            select(EvalRun)
            .where(EvalRun.batch_run_id == batch_run_id)
            .order_by(EvalRun.sample_id, EvalRun.repeat_idx, EvalRun.arm, EvalRun.attempt_seq)
        )
        with self._transaction() as session:
            return [eval_evidence.status(run) for run in session.scalars(stmt)]

    def cancel_run(self, run_uuid: str) -> EvalRunStatusResponse:
        with self._transaction() as session:
            run = session.get(EvalRun, run_uuid)
            if run is None:
                raise NotFoundError("Unknown eval run")
            if run.batch_run_id is not None:
                _lock_trial(session, run)
            session.refresh(run, with_for_update=True)
            if run.execution_status == "canceled":
                return eval_evidence.status(run)
            was_effective = run.is_effective_attempt
            run.execution_status = "canceled"
            run.is_effective_attempt = False
            session.flush()
            if was_effective and run.batch_run_id is not None:
                previous = session.scalar(
                    select(EvalRun)
                    .where(_trial(run), EvalRun.execution_status != "canceled")
                    .order_by(EvalRun.attempt_seq.desc())
                    .limit(1)
                )
                if previous is not None:
                    previous.is_effective_attempt = True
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


def _trial(run: EvalRun | EvalTriggerRequest) -> ColumnElement[bool]:
    return and_(
        EvalRun.batch_run_id == run.batch_run_id,
        EvalRun.sample_id == run.sample_id,
        EvalRun.arm == run.arm,
        EvalRun.repeat_idx == run.repeat_idx,
    )


def _lock_trial(session: Session, run: EvalRun | EvalTriggerRequest) -> None:
    identity = (run.batch_run_id, run.sample_id, run.arm, run.repeat_idx)
    eval_samples.lock(session, "trial:" + eval_samples.payload_sha(identity))


def _supersede(session: Session, request: EvalTriggerRequest) -> None:
    _lock_trial(session, request)
    previous = session.get(EvalRun, request.retry_of_uuid, with_for_update=True)
    latest_seq = session.scalar(select(func.max(EvalRun.attempt_seq)).where(_trial(request)))
    if (
        not previous
        or not previous.is_effective_attempt
        or previous.failure_class != "ENV_INFRA_ERROR"
        or previous.execution_status == "canceled"
        or latest_seq is None
        or request.attempt_seq != latest_seq + 1
    ):
        raise ConflictError("Retry must follow the effective infra failure for this trial")
    prior_payload = request.model_dump(mode="json", exclude={"idempotency_key"})
    prior_payload.update(attempt_seq=previous.attempt_seq, retry_of_uuid=previous.retry_of_uuid)
    if previous.request_payload_sha256 != eval_samples.payload_sha(prior_payload):
        raise ConflictError("Retry must use the same frozen trial inputs")
    previous.is_effective_attempt = False
    session.flush()
