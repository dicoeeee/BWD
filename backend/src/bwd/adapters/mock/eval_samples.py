"""Immutable legacy sample versions, frozen tag queries and mock queue capacity."""

import hashlib
import json
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import ColumnElement, Nullable, and_, func, select, tuple_
from sqlalchemy.orm import Session, aliased

from bwd.adapters.mock import eval_inputs
from bwd.kernel.enums import EvalSampleStatus, ExpectedDisposition
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models.legacy_eval import EvalDatasetRelease, EvalSample, EvalSampleVersion
from bwd.ports.eval_service import (
    DatasetFreezeRequest,
    DatasetReleaseRecord,
    EvalHeatmapResponse,
    EvalSampleUpsertRequest,
    EvalSampleVersionDetail,
    EvalSampleVersionRecord,
    SampleDimensions,
    SampleReproResult,
    SampleTagQueryRequest,
    SampleTagQueryResponse,
    SelectedSample,
)
from bwd.ports.storage import ObjectStoragePort


def payload_sha(payload: object) -> str:
    data = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return hashlib.sha256(data.encode()).hexdigest()


def lock(session: Session, key: str) -> None:
    # Serialize concurrent creation even before a row exists.
    session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))


def effective_source_task_id() -> ColumnElement[str | None]:
    """Resolve a sample's original production source, including heads cleared by older writers."""
    history = aliased(EvalSampleVersion)
    source = history.tags_snapshot["source_task_id"].as_string()
    earliest = (
        select(source)
        .where(history.sample_id == EvalSample.sample_id, source != "")
        .order_by(history.sample_version)
        .limit(1)
        .correlate(EvalSample)
        .scalar_subquery()
    )
    return func.coalesce(earliest, EvalSample.source_task_id)


def record(
    row: EvalSampleVersion, status: str, *, source_task_id: str | None = None
) -> EvalSampleVersionRecord:
    return EvalSampleVersionRecord.model_validate(
        {
            **{
                k: v
                for k, v in row.tags_snapshot.items()
                if k in EvalSampleUpsertRequest.model_fields
            },
            "sample_id": row.sample_id,
            "source_task_id": source_task_id or row.tags_snapshot.get("source_task_id") or None,
            "sample_version": row.sample_version,
            "status": status,
            "problem_input_uri": row.problem_input_uri,
            "scoring_spec_json": row.scoring_spec_json,
            "repro_env_meta": row.repro_env_meta,
            "content_sha256": row.content_sha256,
        }
    )


_PREVIOUS_VERIFIED = "previous_verified_content_sha256"


def version_tags(
    payload: dict[str, Any], owner: EvalSample | None, previous: EvalSampleVersion | None
) -> dict[str, Any]:
    # The locked head holds the repro timestamp until version N+1 replaces it.
    # Archive its proof in N+1 at creation, leaving the frozen row N intact.
    if (
        owner is not None
        and previous is not None
        and owner.current_version == previous.sample_version
        and owner.status == EvalSampleStatus.ACTIVE
        and owner.repro_verified_at is not None
        and previous.repro_env_meta is not None
    ):
        return {**payload, _PREVIOUS_VERIFIED: previous.content_sha256}
    return payload


def version_detail(
    session: Session,
    owner: EvalSample,
    version: int,
    source_task_id: str | None,
    storage: ObjectStoragePort,
    fixtures: Path,
) -> EvalSampleVersionDetail:
    row = session.get(EvalSampleVersion, (owner.sample_id, version))
    if row is None:
        raise NotFoundError("Unknown sample version")
    if version == owner.current_version:
        verified = owner.status == EvalSampleStatus.ACTIVE and owner.repro_verified_at is not None
    else:
        successor = session.get(EvalSampleVersion, (owner.sample_id, version + 1))
        verified = (
            successor is not None
            and successor.tags_snapshot.get(_PREVIOUS_VERIFIED) == row.content_sha256
        )
    sample = record(row, owner.status)
    if source_task_id is not None and sample.expected_disposition == ExpectedDisposition.MUST_FIX:
        verified = repro_admitted(sample, verified, storage, fixtures)
    return EvalSampleVersionDetail(
        **sample.model_dump(exclude={"source_task_id"}),
        source_task_id=source_task_id,
        repro_verified=verified and sample.repro_env_meta is not None,
    )


def repro_admitted(
    version: EvalSampleVersionRecord, recorded: bool, storage: ObjectStoragePort, fixtures: Path
) -> bool:
    """Require recorded verification and validate that version's input under today's rules."""
    if not recorded:
        return False
    try:
        return eval_inputs.reproduced(
            storage, version.problem_input_uri, version.repro_env_meta, fixtures
        )
    except (ConflictError, NotFoundError):
        # An unavailable or corrupt input cannot substantiate this version's old receipt.
        return False


def reproduce(
    session: Session,
    key: str,
    version: int,
    failed: bool,
    storage: ObjectStoragePort,
    fixtures: Path,
) -> SampleReproResult:
    sample = session.get(EvalSample, key, with_for_update=True)
    row = session.get(EvalSampleVersion, (key, version))
    if not sample or not row:
        raise NotFoundError("Unknown sample version")
    if sample.current_version != version or sample.status == EvalSampleStatus.EXCLUDED:
        raise ConflictError("Cannot activate an old or excluded sample")
    version_record = record(row, sample.status)
    verified = not failed and eval_inputs.reproduced(
        storage, row.problem_input_uri, version_record.repro_env_meta, fixtures
    )
    sample.updated_at = datetime.now(UTC)
    sample.repro_verified_at = sample.updated_at if verified else None
    status = EvalSampleStatus.ACTIVE if verified else EvalSampleStatus.SUSPECT_DEFECT
    sample.status = status
    return SampleReproResult(
        sample_id=key,
        sample_version=version,
        verified=verified,
        repro_verified_at=sample.repro_verified_at,
        status=status,
    )


def dataset(session: Session, version: str) -> DatasetReleaseRecord:
    row = session.get(EvalDatasetRelease, version)
    if not row:
        raise NotFoundError("Unknown dataset release")
    return _verified_dataset(row)


def datasets(session: Session) -> list[DatasetReleaseRecord]:
    stmt = select(EvalDatasetRelease).order_by(
        EvalDatasetRelease.created_at.desc(), EvalDatasetRelease.dataset_version
    )
    return [_verified_dataset(row) for row in session.scalars(stmt)]


def _verified_dataset(row: EvalDatasetRelease) -> DatasetReleaseRecord:
    if payload_sha(row.sample_manifest) != row.manifest_sha256:
        raise ConflictError("Dataset manifest digest mismatch")
    return DatasetReleaseRecord.model_validate(row, from_attributes=True)


def freeze(
    session: Session, request: DatasetFreezeRequest, storage: ObjectStoragePort, fixtures: Path
) -> DatasetReleaseRecord:
    lock(session, f"dataset:{request.dataset_version}")
    # A plain SELECT sees all members and their admission data at one MVCC snapshot.
    # A locking scan can recheck a changed row after a concurrent writer commits.
    stmt = (
        select(
            EvalSample.sample_id,
            EvalSample.current_version,
            Nullable(EvalSampleVersion),
            effective_source_task_id(),
            EvalSample.repro_verified_at.is_not(None),
        )
        .select_from(EvalSample)
        .outerjoin(
            EvalSampleVersion,
            and_(
                EvalSampleVersion.sample_id == EvalSample.sample_id,
                EvalSampleVersion.sample_version == EvalSample.current_version,
            ),
        )
        .where(EvalSample.status == EvalSampleStatus.ACTIVE)
    )
    if request.sample_ids is not None:
        stmt = stmt.where(EvalSample.sample_id.in_(request.sample_ids))
    members = session.execute(stmt.order_by(EvalSample.sample_id)).all()
    manifest = [
        {"sample_id": member.sample_id, "sample_version": member.current_version}
        for member in members
    ]
    if not manifest or (
        request.sample_ids is not None and len(set(request.sample_ids)) != len(manifest)
    ):
        raise ConflictError("Dataset must contain active samples")
    digest = payload_sha(manifest)
    row = session.get(EvalDatasetRelease, request.dataset_version)
    if row is None:
        for _, _, version_row, source, repro_recorded in members:
            _check_freeze_admission(version_row, source, repro_recorded, storage, fixtures)
        row = EvalDatasetRelease(
            dataset_version=request.dataset_version,
            sample_manifest=manifest,
            manifest_sha256=digest,
            notes=request.notes,
        )
        session.add(row)
        session.flush()
    elif row.manifest_sha256 != digest or row.notes != request.notes:
        raise ConflictError("Dataset version is immutable")
    return dataset(session, request.dataset_version)


def _check_freeze_admission(
    row: EvalSampleVersion | None,
    source: str | None,
    repro_recorded: bool,
    storage: ObjectStoragePort,
    fixtures: Path,
) -> None:
    if row is None:
        raise ConflictError("Dataset member has no current sample version")
    if source is None:
        return
    version = record(row, EvalSampleStatus.ACTIVE)
    if version.expected_disposition == ExpectedDisposition.MUST_FIX and not repro_admitted(
        version, repro_recorded, storage, fixtures
    ):
        raise ConflictError(f"Missing valid production reproduction for {row.sample_id}")


def _samples(session: Session, request: SampleTagQueryRequest) -> list[EvalSampleVersionRecord]:
    stmt = (
        select(EvalSampleVersion, EvalSample.status, effective_source_task_id())
        .select_from(EvalSampleVersion)
        .join(EvalSample)
        .order_by(EvalSampleVersion.sample_id, EvalSampleVersion.sample_version)
    )
    eligible = (
        None
        if request.eligible_refs is None
        else {(r.sample_id, r.sample_version) for r in request.eligible_refs}
    )
    version_key = tuple_(EvalSampleVersion.sample_id, EvalSampleVersion.sample_version)
    if eligible is not None:
        stmt = stmt.where(version_key.in_(eligible))
    if request.dataset_version is not None:
        release = dataset(session, request.dataset_version)
        pairs = {(s.sample_id, s.sample_version) for s in release.sample_manifest}
        if eligible is not None:
            pairs.intersection_update(eligible)
        rows = session.execute(
            stmt.where(
                tuple_(EvalSampleVersion.sample_id, EvalSampleVersion.sample_version).in_(pairs)
            )
        ).all()
        if len(rows) != len(pairs):
            raise ConflictError("Missing frozen sample version")
        if request.status not in (None, EvalSampleStatus.ACTIVE):
            return []
        return [
            record(row, EvalSampleStatus.ACTIVE, source_task_id=source) for row, _, source in rows
        ]
    stmt = stmt.where(EvalSampleVersion.sample_version == EvalSample.current_version)
    if request.status is not None:
        stmt = stmt.where(EvalSample.status == request.status)
    return [
        record(row, status, source_task_id=source) for row, status, source in session.execute(stmt)
    ]


def _distribution(rows: Sequence[EvalSampleVersionRecord]) -> dict[str, Any]:
    counts: dict[str, Counter[str]] = {}
    for field in (*SampleDimensions.model_fields, "status"):
        counts[field] = Counter()
        for row in rows:
            value = getattr(row, field)
            if field == "custom_tags":
                counts[field].update(set(value))
            else:
                key = str(value).lower() if isinstance(value, bool) else str(value)
                counts[field][key] += 1
    return counts


def query(
    session: Session, request: SampleTagQueryRequest, concurrency: int
) -> SampleTagQueryResponse:
    selected = []
    for row in _samples(session, request):
        repeats = max((r.repeats for r in request.rules if r.matches(row)), default=0)
        if repeats:
            selected.append(SelectedSample(**row.model_dump(), repeats=repeats))
    return SampleTagQueryResponse.from_arm_durations(selected, _distribution(selected), concurrency)


def heatmap(session: Session) -> EvalHeatmapResponse:
    rows = _samples(session, SampleTagQueryRequest(status=None))
    cells = Counter((r.language, r.eval_category_code, r.difficulty) for r in rows)
    return EvalHeatmapResponse(
        total_samples=len(rows),
        dimension_distribution=_distribution(rows),
        cells=tuple(
            {"language": lang, "eval_category_code": code, "difficulty": difficulty, "count": count}
            for (lang, code, difficulty), count in sorted(cells.items())
        ),
    )
