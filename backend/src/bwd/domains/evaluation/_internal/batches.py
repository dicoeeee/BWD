"""Commit the BWD-owned manifest first. Only that committed record drives trial dispatch."""

import hashlib
import json
from collections.abc import Callable
from typing import Any

from sqlalchemy import func, literal, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session, sessionmaker

from bwd.kernel.enums import EvalArm
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models.evaluation import EvalBatchManifest
from bwd.kernel.skills import SKILL_REGISTRY_LOCK
from bwd.ports.eval_service import EvalServicePort, EvalTriggerRequest, EvalTriggerResponse
from bwd.ports.skill_harness import SkillPathCheck

from . import trial_admission
from .manifests import (
    BatchManifest,
    BatchSubmit,
    FrozenPolicy,
    FrozenSample,
    PreviewRequest,
    SkillRef,
)
from .selection import PlanChanged, plan_sha256, select_samples, verify_release
from .tiered import Fence, sample_ref


def _find(db: Session, batch_run_id: str) -> BatchManifest | None:
    row = db.get(EvalBatchManifest, batch_run_id)
    return BatchManifest.model_validate(row, from_attributes=True) if row is not None else None


def _lock_batch_id(db: Session, batch_run_id: str) -> None:
    # A standalone trigger and the first manifest can race before any public row exists.
    db.execute(
        select(
            func.pg_advisory_xact_lock(func.hashtextextended(f"bwd:eval_batch:{batch_run_id}", 0))
        )
    )


def read(db: Session, batch_run_id: str) -> BatchManifest:
    manifest = _find(db, batch_run_id)
    if manifest is None:
        raise NotFoundError("Unknown evaluation batch")
    return manifest


def list_manifests(db: Session) -> list[BatchManifest]:
    stmt = select(EvalBatchManifest).order_by(
        EvalBatchManifest.created_at.desc(), EvalBatchManifest.batch_run_id
    )
    return [BatchManifest.model_validate(row, from_attributes=True) for row in db.scalars(stmt)]


def _submission_fields(request: BatchSubmit) -> dict[str, Any]:
    fields = request.model_dump(
        mode="json", exclude={"policy_migrations", "rules", "expected_plan_sha256"}
    )
    fields["tag_query_rules"] = [r.model_dump(mode="json") for r in request.rules]
    return fields


def _stored_json(db: Session, fields: dict[str, Any]) -> dict[str, Any]:
    # Use the manifest's JSONB representation from the first dispatch onwards.
    # PostgreSQL expands exponents and drops the sign of zero on readback.
    return dict(db.execute(select(literal(fields, type_=JSONB))).scalar_one())


def _same_json(left: object, right: object) -> bool:
    # Python container equality conflates true with 1 (and false with 0).
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def _check_replay(
    manifest: BatchManifest, request: BatchSubmit, fields: dict[str, Any], *, legacy_recording: bool
) -> None:
    if (
        manifest.is_standard_release
        and manifest.selection_policy_json is None
        and not legacy_recording
    ):
        raise ConflictError("Historical recording cannot be submitted through the v2 release path")
    # Compare the submitted policy, not the currently configured cross-scenario slice.
    # A retry must never reselect samples or alter dispatch inputs.
    migrated = {
        s.sample_id: (s.baseline_sample_version, s.candidate_sample_version)
        for s in manifest.frozen_samples
        if s.is_policy_migrated
    }
    submitted = {
        m.sample_id: (m.baseline_sample_version, m.candidate_sample_version)
        for m in request.policy_migrations
    }
    if (
        not _same_json(fields, manifest.model_dump(mode="json", include=set(fields)))
        or not _same_json(migrated, submitted)
        or len(submitted) != len(request.policy_migrations)
    ):
        raise ConflictError("Batch ID already bound to a different submission")
    if request.expected_plan_sha256 is not None:
        # A retry can outlive both the current P0 pool and the estimator configuration.
        raw = manifest.selection_policy_json
        policy = FrozenPolicy.model_validate(raw) if raw is not None else None
        if request.expected_plan_sha256 != plan_sha256(
            request, manifest, manifest.frozen_samples, policy
        ):
            raise ConflictError("Batch ID already bound to a different selection plan")


def persist(
    sessions: sessionmaker[Session],
    service: EvalServicePort,
    request: BatchSubmit,
    cross_tag: str,
    *,
    legacy_recording: bool = False,
    validate_suite: SkillPathCheck | None = None,
    admit: Callable[[Session], None] | None = None,
    retry_of: str | None = None,
) -> BatchManifest:
    with sessions() as db:
        fields = _stored_json(db, _submission_fields(request))
        existing = _find(db, request.batch_run_id)
    if legacy_recording and (
        request.dataset_version != "demo-gate-policy-v1"
        or request.batch_run_id
        not in ("demo-gate-09", "demo-gate-11-" + str(request.s8b_receipt_id))
        or request.skill_id != "ci-self-healing"
        or request.gate_rule_version != "v1"
    ):
        raise ConflictError("Unknown historical demo recording")
    if existing:
        if existing.retry_of_batch_id != retry_of:
            raise ConflictError("Batch ID is bound to a different evaluation attempt")
        _check_replay(existing, request, fields, legacy_recording=legacy_recording)
    release = verify_release(service, request)
    if existing:
        return existing

    query = PreviewRequest(
        dataset_version=request.dataset_version,
        skill_id=request.skill_id,
        optimization_goal=request.optimization_goal,
        rules=request.rules,
        is_standard_release=request.is_standard_release,
        policy_migrations=request.policy_migrations,
    )
    with sessions() as db:
        if not legacy_recording:
            db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        fence = None if legacy_recording else Fence.load(db, request.skill_id)
        result, frozen, policy = select_samples(service, query, cross_tag, fence, release)
    values = fields | result.model_dump(
        mode="json", exclude={"deduped_samples", "dimension_distribution"}
    )
    values["selection_policy_json"] = policy.model_dump(mode="json") if policy else None
    values["frozen_samples"] = [sample.model_dump(mode="json") for sample in frozen]
    with sessions.begin() as db:
        _lock_batch_id(db, request.batch_run_id)
        existing = _find(db, request.batch_run_id)
        if existing:
            if existing.retry_of_batch_id != retry_of:
                raise ConflictError("Batch ID is bound to a different evaluation attempt")
            _check_replay(existing, request, fields, legacy_recording=legacy_recording)
            return existing
        if request.expected_plan_sha256 is not None and request.expected_plan_sha256 != plan_sha256(
            request, result, frozen, policy
        ):
            raise PlanChanged("Selection plan changed. Review the new preview before submitting.")
        if not frozen:
            raise ConflictError("Batch selection contains no frozen sample")
        if service.list_batch_runs(request.batch_run_id):
            raise ConflictError("Batch ID already has independent runs")
        # The live Git suite is an admission condition for the first freeze.
        if request.is_standard_release and fence is not None:
            db.execute(
                select(func.pg_advisory_xact_lock_shared(func.hashtext(SKILL_REGISTRY_LOCK)))
            )
            current = Fence.load(db, request.skill_id)
            if current != fence:
                raise ConflictError("Skill or bindings changed during selection. Rerun S8")
            if validate_suite is not None:
                validate_suite(current.skill)
            if admit is not None:
                admit(db)
            if policy is not None:
                required = set(policy.required_generic_p0_refs + policy.required_scoped_p0_refs)
                active = {
                    sample_ref(row)
                    for row in service.list_sample_routing()
                    if row.is_must_pass and current.includes(row)
                }
                if active != required:
                    if request.expected_plan_sha256 is not None:
                        raise PlanChanged("Active P0 obligations changed during selection")
                    raise ConflictError("Active P0 obligations changed during selection")
        row = EvalBatchManifest(**values, retry_of_batch_id=retry_of)
        db.add(row)
        db.flush()
        return BatchManifest.model_validate(row, from_attributes=True)


def _trial_request(
    manifest: BatchManifest,
    sample: FrozenSample,
    arm: EvalArm,
    repeat_idx: int,
    attempt_seq: int = 1,
    retry_of_uuid: str | None = None,
) -> EvalTriggerRequest:
    if arm == EvalArm.BASELINE:
        skill = SkillRef.model_validate(manifest.baseline_skill_ref)
        version, product = sample.baseline_sample_version, sample.baseline_product_id
        snapshot = manifest.baseline_snapshot_id
    else:
        skill = SkillRef.model_validate(manifest.candidate_skill_ref)
        version, product = sample.candidate_sample_version, sample.product_id
        snapshot = manifest.candidate_snapshot_id
    if product is None:
        raise ConflictError("Frozen sample lacks its dispatch product")
    trial = [manifest.batch_run_id, sample.sample_id, version, arm, repeat_idx, attempt_seq]
    key = hashlib.sha256(json.dumps(trial, separators=(",", ":")).encode()).hexdigest()
    return EvalTriggerRequest(
        batch_run_id=manifest.batch_run_id,
        sample_id=sample.sample_id,
        sample_version=version,
        arm=arm,
        repeat_idx=repeat_idx,
        attempt_seq=attempt_seq,
        retry_of_uuid=retry_of_uuid,
        idempotency_key=key,
        expected_enterprise_bundle_sha256=skill.enterprise_bundle_sha256,
        skill_download_config=skill.skill_download_config,
        model_id=skill.model_id,
        bwd_snapshot_id=snapshot,
        product_id=product,
    )


def dispatch(
    service: EvalServicePort,
    manifest: BatchManifest,
    *,
    deliver: Callable[[EvalTriggerRequest], EvalTriggerResponse] | None = None,
) -> None:
    enqueue = deliver or service.trigger_run
    for sample in manifest.frozen_samples:
        for repeat_idx in range(1, sample.repeats + 1):
            for arm in EvalArm:
                enqueue(_trial_request(manifest, sample, arm, repeat_idx))


type HistoricalDownload = Callable[[BatchManifest], dict[str, str]]


def trigger_run(
    sessions: sessionmaker[Session],
    service: EvalServicePort,
    request: EvalTriggerRequest,
    historical_download: HistoricalDownload | None = None,
    admission: trial_admission.DispatchAdmission | None = None,
) -> EvalTriggerResponse:
    if request.batch_run_id is None:
        return service.trigger_run(request)
    with sessions.begin() as db:
        _lock_batch_id(db, request.batch_run_id)
        manifest = _find(db, request.batch_run_id)
        if manifest is None:
            # Hold the ID until the independent writer commits. A subsequent freeze
            # checks for these runs before it can claim the ID.
            return service.trigger_run(request)
        archived = db.get_one(EvalBatchManifest, request.batch_run_id).archived_runs_json
        if archived is not None and not any(
            (
                r.get("arm"),
                r.get("sample_id"),
                r.get("sample_version"),
                r.get("repeat_idx"),
                r.get("attempt_seq"),
            )
            == (
                request.arm,
                request.sample_id,
                request.sample_version,
                request.repeat_idx,
                request.attempt_seq,
            )
            for r in archived
        ):
            raise ConflictError("历史报告已归档，请从新批次开始评测。")
        fields = _stored_json(db, request.model_dump(mode="json"))
    sample = next((s for s in manifest.frozen_samples if s.sample_id == request.sample_id), None)
    if (
        sample is None
        or request.arm is None
        or not request.repeat_idx
        or request.repeat_idx > sample.repeats
    ):
        raise ConflictError("Trial is outside the frozen batch")
    expected = _trial_request(
        manifest,
        sample,
        request.arm,
        request.repeat_idx,
        request.attempt_seq,
        request.retry_of_uuid,
    )
    if not _same_json(fields, expected.model_dump(mode="json")):
        raise ConflictError("Trial inputs differ from the frozen batch")
    # Authenticate the exact frozen request first. Only the host download gets upgraded.
    if (
        manifest.is_standard_release
        and expected.arm == EvalArm.CANDIDATE
        and expected.skill_download_config.keys() == {"candidate_tag"}
        and historical_download is not None
    ):
        expected = expected.model_copy(
            update={"skill_download_config": historical_download(manifest)}
        )
    return trial_admission.trigger(sessions, service, manifest, expected, admission)
