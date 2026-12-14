"""Reconcile one BA bundle. The caller owns the page transaction."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bwd.kernel import skill_queries
from bwd.kernel.digests import compute_lineage_id
from bwd.kernel.enums import PostAdoptionLabel, SchedulerExitReason, SignalTagBase
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models.collector import (
    HealingRound,
    HealingTask,
    MrBackfillEvent,
    RoundAttempt,
    RoundClassification,
)
from bwd.kernel.skills import SKILL_REGISTRY_LOCK, match_binding
from bwd.ports.ba import BaPlatformPort, BaRound, BaTaskBundle
from bwd.ports.storage import ObjectStoragePort

from .backfill import refresh_ba_observation
from .report import parse_report
from .signals import outer_run_id, refresh_tags
from .views import Attempt, Classification


class Archive:
    """Content-addressed writes cannot damage an earlier page on rollback or replay."""

    def __init__(self, ba: BaPlatformPort, storage: ObjectStoragePort, task_id: str):
        self.ba = ba
        self.storage = storage
        self.prefix = "collector/ba/" + hashlib.sha256(task_id.encode()).hexdigest()
        self.uris: dict[str, str] = {}

    def save(self, ref: str, data: bytes) -> str:
        if ref not in self.uris:
            key = f"{self.prefix}/{hashlib.sha256(data).hexdigest()}"
            self.uris[ref] = self.storage.put_bytes(key, data)
        return self.uris[ref]

    def uri(self, ref: str) -> str:
        if ref not in self.uris:
            self.save(ref, self.ba.fetch_artifact_bytes(ref))
        return self.uris[ref]


def _assign(
    row: HealingTask | HealingRound | RoundAttempt | RoundClassification,
    fields: dict[str, Any],
) -> None:
    changes = {k: v for k, v in fields.items() if getattr(row, k) != v}
    for name, value in changes.items():
        setattr(row, name, value)
    if changes and isinstance(row, (HealingTask, HealingRound)):
        row.updated_at = datetime.now(UTC)


def _host_attempts(data: bytes, invocation_id: str) -> list[Attempt]:
    records = json.loads(data)
    if isinstance(records, dict):
        records = records["attempts"]
    if not isinstance(records, list):
        raise ValueError("Expected a list of BA attempts")
    attempts = []
    for record in records:
        if record.get("invocation_id", invocation_id) != invocation_id:
            raise ConflictError("BA attempt belongs to another invocation")
        attempts.append(Attempt.model_validate(record))
    if len({a.attempt_idx for a in attempts}) != len(attempts):
        raise ConflictError("Duplicate BA attempt index")
    return attempts


def _save_attempts(db: Session, invocation_id: str, attempts: list[Attempt]) -> None:
    query = select(RoundAttempt).filter_by(invocation_id=invocation_id)
    existing = {row.attempt_idx: row for row in db.scalars(query)}
    for attempt in attempts:
        values = attempt.model_dump(mode="json")
        row = existing.pop(attempt.attempt_idx, None)
        if row is None:
            db.add(RoundAttempt(invocation_id=invocation_id, **values))
        else:
            _assign(row, values)
    for obsolete in existing.values():
        db.delete(obsolete)


def _save_classifications(
    db: Session, task_id: str, round_no: int, classifications: list[Classification]
) -> None:
    query = select(RoundClassification).filter_by(healing_task_id=task_id, round_no=round_no)
    existing = {row.failure_object_idx: row for row in db.scalars(query)}
    for obj in classifications:
        values = obj.model_dump(mode="json")
        row = existing.pop(obj.failure_object_idx, None)
        if row is None:
            db.add(RoundClassification(healing_task_id=task_id, round_no=round_no, **values))
        else:
            _assign(row, values)
    for obsolete in existing.values():
        db.delete(obsolete)


def _save_round(db: Session, archive: Archive, task: HealingTask, item: BaRound) -> None:
    task_id = task.healing_task_id
    row = db.get(HealingRound, (task_id, item.round_no))
    if row and row.invocation_id != item.invocation_id:
        raise ConflictError("BA changed the invocation of an archived round")

    uris = dict(row.artifacts_uris) if row else {}
    report = None
    attempts = None
    for name, ref in item.artifact_refs.items():
        if name == "report":
            try:
                data = archive.ba.fetch_artifact_bytes(ref)
            except NotFoundError:
                if item.scheduler_exit_reason == SchedulerExitReason.TIMEOUT_30M:
                    continue
                raise
            archived = archive.save(ref, data)
            parsed = parse_report(data)
            if parsed.invocation_id is not None and parsed.invocation_id != item.invocation_id:
                uris["mismatched_report"] = archived
                continue
            uris[name] = archived
            report = parsed
        elif name == "attempts":
            data = archive.ba.fetch_artifact_bytes(ref)
            uris[name] = archive.save(ref, data)
            attempts = _host_attempts(data, item.invocation_id)
        else:
            uris[name] = archive.uri(ref)

    values = item.model_dump(
        mode="json", exclude_unset=True, exclude={"artifact_refs", "agent_report_outcome"}
    )
    stored_id = row.outer_verify_run_id if row else None
    previous_id = outer_run_id(stored_id)
    run_id = outer_run_id(values.get("outer_verify_run_id", previous_id))
    if "outer_verify_run_id" in values or stored_id != run_id:
        values["outer_verify_run_id"] = run_id
    if run_id is None and (task.entry_scenario == "version_pipeline" or previous_id is not None):
        values["outer_verify_status"] = None
    elif previous_id != run_id:
        values["outer_verify_status"] = item.outer_verify_status
    values.update(artifacts_uris=uris, report_missing="report" not in uris)
    if report is not None:
        values.update(
            agent_report_outcome=report.outcome.value if report.outcome else None,
            parsed_report_sections=report.sections,
        )
    elif "report" not in uris:
        values["agent_report_outcome"] = None

    if row is None:
        row = HealingRound(healing_task_id=task_id, **values)
        db.add(row)
    else:
        _assign(row, values)
    db.flush()

    if report is not None:
        _save_classifications(db, task_id, item.round_no, report.classifications)
        if "attempts" not in uris:
            attempts = report.attempts(row.candidate_fingerprint, uris["report"])
    if attempts is not None:
        _save_attempts(db, item.invocation_id, attempts)


def _execution_utc(stamp: datetime) -> datetime:
    # Legacy BA timestamps without offsets denote UTC, regardless of host or DB timezone.
    return stamp.replace(tzinfo=UTC) if stamp.utcoffset() is None else stamp.astimezone(UTC)


def _resolve_skill(
    db: Session, storage: ObjectStoragePort, bundle: BaTaskBundle, ref_ts: datetime
) -> dict[str, str]:
    if bundle.skill_id is not None:
        try:
            skill_queries.skill(db, bundle.skill_id)
        except NotFoundError as exc:
            raise ConflictError(f"Unknown BA Skill: {bundle.skill_id}") from exc
        return dict(skill_id=bundle.skill_id, skill_resolution_source="ba_explicit")

    task = bundle.task
    db.execute(select(func.pg_advisory_xact_lock_shared(func.hashtext(SKILL_REGISTRY_LOCK))))
    bindings = skill_queries.bindings(db, active=False)
    scope = (task.entry_scenario, task.product_id, task.project_id, task.repo_id)
    if any(ref_ts < b.updated_at <= task.ba_updated_at and b.covers(*scope) for b in bindings):
        raise ConflictError(
            f"Binding changed after execution of {task.healing_task_id}. "
            "BA must supply the execution-time skill_id"
        )
    binding = match_binding(bindings, *scope)
    if binding is None:
        raise ConflictError(
            f"No Skill binding for BA task {task.healing_task_id} on {task.entry_scenario}"
        )
    snapshot = binding.model_dump_json().encode()
    digest = hashlib.sha256(snapshot).hexdigest()
    ref = storage.put_bytes(f"collector/bindings/{digest}.json", snapshot)
    return dict(
        skill_id=binding.skill_id,
        skill_resolution_source="binding_resolved",
        binding_snapshot_ref=ref,
    )


def save_bundle(
    db: Session, ba: BaPlatformPort, storage: ObjectStoragePort, bundle: BaTaskBundle
) -> None:
    task = bundle.task
    key = task.healing_task_id
    row = db.get(HealingTask, key, with_for_update=True)
    if row:
        if (row.product_id, row.project_id) != (task.product_id, task.project_id):
            raise ConflictError("BA changed the scope of an archived task")
        # Reconcile equal timestamps too: seed data may predate BA's corrections.
        if row.ba_updated_at and row.ba_updated_at > task.ba_updated_at:
            return

    archive = Archive(ba, storage, key)
    started = _execution_utc(task.task_started_at)
    finished = _execution_utc(task.task_finished_at) if task.task_finished_at else None
    fp = task.repro_env_meta.expected_failure_fingerprint if task.repro_env_meta else ""
    values = task.model_dump(mode="json")
    values.update(
        lineage_id=compute_lineage_id(
            task.product_id, key, task.repo_id, task.mr_iid, " ".join(fp.split())
        ),
        ba_updated_at=task.ba_updated_at,
        task_started_at=started,
        task_finished_at=finished,
    )
    if task.repo_id and task.mr_iid:
        values["mr_ref"] = f"{task.repo_id}!{task.mr_iid}"
    if task.candidate_diff_uri is not None:
        values["candidate_diff_uri"] = archive.uri(task.candidate_diff_uri)
    # Keep a validator finding bound to the same extracted candidate on BA replay.
    manifest_error = bool(
        row
        and row.diff_extract_status == "extracted"
        and row.candidate_diff_uri == values["candidate_diff_uri"]
        and SignalTagBase.MANIFEST_ERROR in row.signal_tags
    )
    event = db.get(MrBackfillEvent, key) if row is not None else None
    if row is None:
        route = _resolve_skill(db, storage, bundle, finished or started)
        row = HealingTask(**values, **route)
        db.add(row)
    else:
        if event and (event.repo_id, event.mr_iid) != (task.repo_id, task.mr_iid):
            db.delete(event)
            event = None
        if event is None:
            values["post_adoption_label"] = PostAdoptionLabel.N_A
        _assign(row, values)
    db.flush()
    for item in bundle.rounds:
        _save_round(db, archive, row, item)
    refresh_tags(db, row, manifest_error=manifest_error)
    if event is not None:
        refresh_ba_observation(
            db,
            row,
            event,
            storage,
            clicked=bundle.click_apply_event,
            clicked_at=bundle.click_apply_at,
        )
