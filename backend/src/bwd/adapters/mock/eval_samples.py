"""Immutable legacy sample versions, frozen tag queries and mock queue capacity."""

import hashlib
import json
import math
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from bwd.kernel.enums import EvalP95EstimationBasis, EvalSampleStatus, ExpectedDisposition
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models.legacy_eval import EvalDatasetRelease, EvalSample, EvalSampleVersion
from bwd.ports.eval_service import (
    DatasetFreezeRequest,
    DatasetReleaseRecord,
    EvalHeatmapResponse,
    EvalSampleUpsertRequest,
    EvalSampleVersionRecord,
    SampleDimensions,
    SampleReproResult,
    SampleTagQueryRequest,
    SampleTagQueryResponse,
    SampleTagRule,
    SelectedSample,
)


def payload_sha(payload: object) -> str:
    data = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return hashlib.sha256(data.encode()).hexdigest()


def lock(session: Session, key: str) -> None:
    # Serialize concurrent creation even before a row exists.
    session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))


def record(row: EvalSampleVersion, status: str) -> EvalSampleVersionRecord:
    return EvalSampleVersionRecord.model_validate(
        {
            **row.tags_snapshot,
            "sample_id": row.sample_id,
            "sample_version": row.sample_version,
            "status": status,
            "problem_input_uri": row.problem_input_uri,
            "scoring_spec_json": row.scoring_spec_json,
            "repro_env_meta": row.repro_env_meta,
            "content_sha256": row.content_sha256,
        }
    )


def upsert(session: Session, request: EvalSampleUpsertRequest) -> EvalSampleVersionRecord:
    lock(session, f"sample:{request.sample_id}")
    sample = session.get(EvalSample, request.sample_id, with_for_update=True)
    payload = request.model_dump(mode="json", exclude={"status"})
    scoring = payload["scoring_spec_json"]
    for key in ("expected_disposition", "expected_route"):
        if scoring.setdefault(key, payload[key]) != payload[key]:
            raise ValueError(f"Conflicting scoring criterion: {key}")
    digest = payload_sha(payload)
    version = 1 if sample is None else sample.current_version + 1
    status = request.status
    if sample:
        previous = session.get(EvalSampleVersion, (sample.sample_id, sample.current_version))
        if (
            previous
            and previous.content_sha256 == digest
            and (status == sample.status or "status" not in request.model_fields_set)
        ):
            return record(previous, sample.status)
    if (
        request.source_task_id
        and request.expected_disposition == ExpectedDisposition.MUST_FIX
        and status == EvalSampleStatus.ACTIVE
    ):
        raise ConflictError("Production samples require reproduction of the new version")
    inputs = {
        k: payload.pop(k) for k in ("problem_input_uri", "scoring_spec_json", "repro_env_meta")
    }
    if sample is None:
        sample = EvalSample(**payload)
        session.add(sample)
    else:
        for k, value in payload.items():
            setattr(sample, k, value)
    sample.current_version = version
    sample.status = status
    sample.repro_verified_at = None
    sample.updated_at = datetime.now(UTC)
    session.flush()
    row = EvalSampleVersion(
        sample_id=request.sample_id,
        sample_version=version,
        content_sha256=digest,
        tags_snapshot=payload,
        **inputs,
    )
    session.add(row)
    return record(row, status)


def reproduce(session: Session, key: str, version: int, failed: bool) -> SampleReproResult:
    sample = session.get(EvalSample, key, with_for_update=True)
    row = session.get(EvalSampleVersion, (key, version))
    if not sample or not row:
        raise NotFoundError("Unknown sample version")
    if sample.current_version != version or sample.status == EvalSampleStatus.EXCLUDED:
        raise ConflictError("Cannot activate an old or excluded sample")
    # Simulate the legacy runner. Never execute a caller-supplied build command on the host.
    verified = record(row, sample.status).repro_env_meta is not None and not failed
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
    if payload_sha(row.sample_manifest) != row.manifest_sha256:
        raise ConflictError("Dataset manifest digest mismatch")
    return DatasetReleaseRecord.model_validate(row, from_attributes=True)


def freeze(session: Session, request: DatasetFreezeRequest) -> DatasetReleaseRecord:
    lock(session, f"dataset:{request.dataset_version}")
    stmt = select(EvalSample.sample_id, EvalSample.current_version).where(
        EvalSample.status == EvalSampleStatus.ACTIVE
    )
    if request.sample_ids is not None:
        stmt = stmt.where(EvalSample.sample_id.in_(request.sample_ids))
    manifest = [
        {"sample_id": key, "sample_version": version}
        for key, version in session.execute(stmt.order_by(EvalSample.sample_id))
    ]
    if not manifest or (
        request.sample_ids is not None and len(set(request.sample_ids)) != len(manifest)
    ):
        raise ConflictError("Dataset must contain active samples")
    digest = payload_sha(manifest)
    row = session.get(EvalDatasetRelease, request.dataset_version)
    if row is None:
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


def _samples(session: Session, request: SampleTagQueryRequest) -> list[EvalSampleVersionRecord]:
    if request.dataset_version is not None:
        release = dataset(session, request.dataset_version)
        pairs = [(s.sample_id, s.sample_version) for s in release.sample_manifest]
        rows = session.scalars(
            select(EvalSampleVersion)
            .where(tuple_(EvalSampleVersion.sample_id, EvalSampleVersion.sample_version).in_(pairs))
            .order_by(EvalSampleVersion.sample_id, EvalSampleVersion.sample_version)
        ).all()
        if len(rows) != len(pairs):
            raise ConflictError("Missing frozen sample version")
        if request.status not in (None, EvalSampleStatus.ACTIVE):
            return []
        return [record(row, EvalSampleStatus.ACTIVE) for row in rows]
    stmt = (
        select(EvalSampleVersion, EvalSample.status)
        .join(EvalSample)
        .where(EvalSampleVersion.sample_version == EvalSample.current_version)
        .order_by(EvalSample.sample_id)
    )
    if request.status is not None:
        stmt = stmt.where(EvalSample.status == request.status)
    return [record(row, status) for row, status in session.execute(stmt)]


def _matches(row: EvalSampleVersionRecord, rule: SampleTagRule) -> bool:
    for name, value in rule.filters.items():
        options = value if isinstance(value, tuple) else (value,)
        if name == "custom_tags":
            if not set(options).issubset(row.custom_tags):
                return False
        elif getattr(row, name) not in options:
            return False
    return True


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
        repeats = max((r.repeats for r in request.rules if _matches(row, r)), default=0)
        if repeats:
            selected.append(SelectedSample(**row.model_dump(), repeats=repeats))
    paired = sum(row.repeats for row in selected)
    minutes = sum(row.avg_duration_min * row.repeats * 2 for row in selected)
    longest = max((row.avg_duration_min for row in selected), default=0)
    # Mock queue has no historical percentiles. Budget 20% above mean load / workers.
    p95 = math.ceil(1.2 * max(longest, minutes / concurrency))
    return SampleTagQueryResponse(
        deduped_samples=tuple(selected),
        paired_runs=paired,
        total_executions=2 * paired,
        estimated_container_hours=minutes / 60,
        available_concurrency=concurrency,
        estimated_p95_minutes=p95,
        p95_estimation_basis=EvalP95EstimationBasis.HEURISTIC_FROM_AVG,
        dimension_distribution=_distribution(selected),
    )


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
