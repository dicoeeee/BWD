"""Serialize sample edits and preserve provenance across the legacy version history."""

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.adapters.mock import eval_inputs, eval_samples
from bwd.kernel.enums import EvalSampleStatus, EvalSplit, ExpectedDisposition
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models.legacy_eval import EvalSample, EvalSampleVersion
from bwd.ports.eval_service import (
    EvalSamplePatchRequest,
    EvalSampleUpsertRequest,
    EvalSampleVersionRecord,
)
from bwd.ports.storage import ObjectStoragePort

_INACTIVE = (EvalSampleStatus.EXCLUDED, EvalSampleStatus.SUSPECT_DEFECT)


def source_task_id(session: Session, owner: EvalSample) -> str | None:
    return session.scalar(
        select(eval_samples.effective_source_task_id()).where(
            EvalSample.sample_id == owner.sample_id
        )
    )


def _locked_head(session: Session, key: str) -> tuple[EvalSample | None, EvalSampleVersion | None]:
    eval_samples.lock(session, f"sample:{key}")
    owner = session.get(EvalSample, key, with_for_update=True)
    if owner is None:
        return None, None
    previous = session.get(EvalSampleVersion, (key, owner.current_version))
    if previous is None:
        raise NotFoundError("Unknown current sample version")
    return owner, previous


def _set_status(
    owner: EvalSample, row: EvalSampleVersion, status: EvalSampleStatus, source: str | None
) -> EvalSampleVersionRecord:
    if owner.status != status:
        owner.status = status
        owner.repro_verified_at = None
        owner.updated_at = datetime.now(UTC)
    owner.source_task_id = source
    return eval_samples.record(row, owner.status).model_copy(update={"source_task_id": source})


def patch(
    session: Session,
    key: str,
    changes: EvalSamplePatchRequest,
    storage: ObjectStoragePort,
    fixtures: Path,
) -> EvalSampleVersionRecord:
    owner, previous = _locked_head(session, key)
    if owner is None or previous is None:
        raise NotFoundError("Unknown sample")
    source = source_task_id(session, owner)
    if changes.model_fields_set == {"status"} and changes.status in _INACTIVE:
        return _set_status(owner, previous, changes.status, source)

    payload = eval_samples.record(previous, owner.status).model_dump(
        mode="json", exclude={"content_sha256", "sample_version", "status"}
    )
    updates = changes.model_dump(mode="json", exclude_unset=True)
    for name in ("expected_disposition", "expected_route"):
        if name in updates and "scoring_spec_json" not in updates:
            payload["scoring_spec_json"][name] = updates[name]
    payload.update(updates)
    if (
        owner.status != EvalSampleStatus.ACTIVE
        or not (source or payload["source_task_id"])
        or payload["expected_disposition"] != ExpectedDisposition.MUST_FIX
    ):
        payload.setdefault("status", owner.status)
    request = EvalSampleUpsertRequest.model_validate(payload)
    return _write(
        session,
        request,
        owner,
        previous,
        source,
        storage,
        fixtures,
        new_version_split=changes.split or EvalSplit.REGRESSION,
    )


def upsert(
    session: Session,
    request: EvalSampleUpsertRequest,
    storage: ObjectStoragePort,
    fixtures: Path,
) -> EvalSampleVersionRecord:
    owner, previous = _locked_head(session, request.sample_id)
    source = source_task_id(session, owner) if owner else None
    return _write(
        session,
        request,
        owner,
        previous,
        source,
        storage,
        fixtures,
        new_version_split=request.split,
    )


def _write(
    session: Session,
    request: EvalSampleUpsertRequest,
    owner: EvalSample | None,
    previous: EvalSampleVersion | None,
    source: str | None,
    storage: ObjectStoragePort,
    fixtures: Path,
    *,
    new_version_split: EvalSplit,
) -> EvalSampleVersionRecord:
    if source and request.source_task_id not in (None, source):
        raise ConflictError("Cannot replace a production sample's source task")
    payload = request.model_dump(mode="json", exclude={"status"})
    payload["source_task_id"] = source or request.source_task_id
    scoring = payload["scoring_spec_json"]
    for key in ("expected_disposition", "expected_route"):
        if scoring.setdefault(key, payload[key]) != payload[key]:
            raise ConflictError(f"Conflicting scoring criterion: {key}")
    status = request.status
    if (
        owner
        and previous
        and status in _INACTIVE
        and eval_samples.payload_sha(payload) == previous.content_sha256
    ):
        # Full DTO callers may return the previously pinned URI and unchanged
        # contents. That request also needs only a lifecycle update.
        return _set_status(owner, previous, status, payload["source_task_id"])

    payload["problem_input_uri"] = eval_inputs.pin_input(
        storage, request.problem_input_uri, fixtures
    )
    digest = eval_samples.payload_sha(payload)
    same = previous is not None and previous.content_sha256 == digest
    if owner and previous and same:
        if status == owner.status or "status" not in request.model_fields_set:
            return eval_samples.record(previous, owner.status)
    if (
        payload["source_task_id"]
        and request.expected_disposition == ExpectedDisposition.MUST_FIX
        and status == EvalSampleStatus.ACTIVE
    ):
        raise ConflictError("Production samples require reproduction of the new version")
    if owner and previous and same:
        return _set_status(owner, previous, status, payload["source_task_id"])
    if new_version_split != EvalSplit.REGRESSION:
        raise ConflictError("Phase 1 sample versions use the regression split")
    if payload["split"] != new_version_split:
        # A partial edit can inherit dev/holdout data only while addressing the
        # same immutable version. A newly minted version enters regression.
        payload["split"] = new_version_split
        digest = eval_samples.payload_sha(payload)

    inputs = {
        k: payload.pop(k) for k in ("problem_input_uri", "scoring_spec_json", "repro_env_meta")
    }
    tags = eval_samples.version_tags(payload, owner, previous)
    version = 1 if owner is None else owner.current_version + 1
    if owner is None:
        owner = EvalSample(**payload)
        session.add(owner)
    else:
        for key, value in payload.items():
            setattr(owner, key, value)
    owner.current_version = version
    owner.status = status
    owner.repro_verified_at = None
    owner.updated_at = datetime.now(UTC)
    session.flush()
    row = EvalSampleVersion(
        sample_id=request.sample_id,
        sample_version=version,
        content_sha256=digest,
        tags_snapshot=tags,
        **inputs,
    )
    session.add(row)
    return eval_samples.record(row, status)
