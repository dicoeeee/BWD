"""Periodic T+N collection. Each original task is reconciled in its own transaction."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from bwd.kernel.dtos import RepoFileRef
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models.collector import HealingRound, HealingTask, MrBackfillEvent
from bwd.ports.ba import BaPlatformPort
from bwd.ports.code_host import CodeHostMrPort, MrLifecycleSnapshot
from bwd.ports.storage import ObjectStoragePort

from .adoption import Changes, classify_adoption, edits_by_file

SYNC_MR_JOB = "collector.sync_mr_backfill"


def _archive(storage: ObjectStoragePort, data: str) -> str:
    raw = data.encode()
    return storage.put_bytes("collector/mr/" + hashlib.sha256(raw).hexdigest(), raw)


def _candidate(
    storage: ObjectStoragePort,
    task: HealingTask,
    rounds: list[HealingRound],
) -> tuple[Changes, str | None]:
    uri = task.candidate_diff_uri
    latest = rounds[-1] if rounds else None
    winner = next(
        (
            r
            for r in reversed(rounds)
            if r.artifacts_uris.get("candidate_diff")
            and (uri is None or r.artifacts_uris["candidate_diff"] == uri)
        ),
        None,
    )
    if winner is None and latest and not latest.artifacts_uris.get("candidate_diff"):
        winner = latest
    # Retain an earlier observed candidate even if the last round lost its manifest.
    # Its presence does not change the task-level eligibility for a post-label.
    if uri is None and winner:
        uri = winner.artifacts_uris.get("candidate_diff")
    fingerprint = winner.candidate_fingerprint if winner else None
    if not uri:
        return {}, fingerprint
    manifest = winner.artifacts_uris.get("manifest") if winner else None
    refs: list[RepoFileRef] = []
    if manifest:
        # Consume BA's normalized file references when available. Enterprise manifest
        # validation and its rule hits belong to the external validator.
        try:
            raw = json.loads(storage.get_bytes(manifest))
            if isinstance(raw, dict):
                refs = [RepoFileRef.model_validate(item) for item in raw.get("modified_files", [])]
        except (ValueError, TypeError):
            pass
    patch = storage.get_bytes(uri).decode("utf-8", errors="replace")
    owners = [r["repo_id"] for r in task.repo_baselines]
    return edits_by_file(patch, refs, task.repo_id or "", owners), fingerprint


def _archived_patch(
    storage: ObjectStoragePort, event: MrBackfillEvent, repo_id: str, uri: str
) -> tuple[str, list[RepoFileRef]]:
    files = [
        RepoFileRef.model_validate(f) for f in event.human_modified_files if f["repo_id"] == repo_id
    ]
    return storage.get_bytes(uri).decode(), files


def _human_edits(repo_id: str, patch: str, files: list[RepoFileRef]) -> Changes:
    parsed = edits_by_file(patch, files, repo_id)
    return {f: parsed.get(f, ()) for f in files}


def _human(
    host: CodeHostMrPort,
    storage: ObjectStoragePort,
    snapshot: MrLifecycleSnapshot,
    previous: MrBackfillEvent | None,
) -> tuple[list[dict[str, Any]], Changes, str | None]:
    ranges: list[dict[str, Any]] = []
    changes: Changes = {}
    pieces = []
    by_repo = {r["repo_id"]: r for r in previous.repo_diff_ranges} if previous else {}
    seen: set[str] = set()
    for r in sorted(snapshot.repo_ranges, key=lambda r: r.repo_id):
        if r.repo_id in seen:
            raise ConflictError("Duplicate repository in MR commit ranges")
        seen.add(r.repo_id)
        head = r.green_sha or r.source_head_sha
        uri = None
        if head:
            prior = by_repo.get(r.repo_id, {})
            if (
                (prior.get("diff_base_sha"), prior.get("diff_head_sha")) == (r.failed_sha, head)
                and prior.get("diff_uri")
                and previous
                and storage.exists(prior["diff_uri"])
            ):
                uri = prior["diff_uri"]
                patch, files = _archived_patch(storage, previous, r.repo_id, prior["diff_uri"])
            else:
                diff = host.compute_commit_diff(r.repo_id, r.failed_sha, head)
                patch, files = diff.diff_text, list(diff.modified_files)
                if any(f.repo_id != r.repo_id for f in files):
                    raise ConflictError("Git diff contains a file from another repository")
                uri = _archive(storage, patch)
            changes.update(_human_edits(r.repo_id, patch, files))
            pieces.append((r.repo_id, patch))
        ranges.append(
            {
                **r.model_dump(),
                "diff_base_sha": r.failed_sha,
                "diff_head_sha": head,
                "diff_uri": uri,
            }
        )
    if len(pieces) == 1:
        combined = next(r["diff_uri"] for r in ranges if r["diff_uri"])
    elif pieces:
        if (
            previous
            and ranges == previous.repo_diff_ranges
            and previous.human_net_diff_uri
            and storage.exists(previous.human_net_diff_uri)
        ):
            combined = previous.human_net_diff_uri
        else:
            combined = _archive(
                storage, "\n".join(f"# repo {repo}\n{patch}" for repo, patch in pieces)
            )
    else:
        combined = None
    return ranges, changes, combined


def _files(edits: Changes) -> list[dict[str, Any]]:
    return [ref.model_dump() for ref in sorted(edits, key=lambda f: (f.repo_id, f.path))]


def _save_observation(
    db: Session,
    task: HealingTask,
    event: MrBackfillEvent,
    storage: ObjectStoragePort,
    human: Changes,
    lifecycle: dict[str, Any],
    *,
    clicked: bool,
    clicked_at: datetime | None,
) -> bool:
    rounds = list(
        db.scalars(
            select(HealingRound)
            .filter_by(healing_task_id=task.healing_task_id)
            .order_by(HealingRound.round_no)
        )
    )
    for field, value in lifecycle.items():
        setattr(event, field, value)
    ranges = event.repo_diff_ranges
    if event.mr_state != "merged" and (
        event.merged_at is not None
        or event.merged_commit_sha is not None
        or any(r.get("merged_sha") for r in ranges)
    ):
        raise ConflictError("Unmerged MR observation contains merge metadata")
    candidate, fingerprint = _candidate(storage, task, rounds)
    adoption = classify_adoption(
        extracted=task.diff_extract_status == "extracted",
        advised=bool(rounds and rounds[-1].agent_report_outcome == "repair_advised"),
        state=event.mr_state,
        clicked=clicked,
        reverted=event.reverted_event,
        complete=bool(ranges) and all(r["diff_uri"] for r in ranges),
        candidate=candidate,
        human=human,
    )
    event.click_apply_event = clicked
    event.click_apply_at = clicked_at
    event.candidate_fingerprint = fingerprint
    event.candidate_modified_files = _files(candidate)
    event.diff_similarity_score = adoption.similarity
    label_changed = task.post_adoption_label != adoption.label
    if label_changed:
        task.post_adoption_label = adoption.label
        task.updated_at = datetime.now(UTC)
    if label_changed or db.is_modified(event):
        event.last_synced_at = datetime.now(UTC)
        db.add(event)
        return True
    return False


def refresh_ba_observation(
    db: Session,
    task: HealingTask,
    event: MrBackfillEvent,
    storage: ObjectStoragePort,
    *,
    clicked: bool,
    clicked_at: datetime | None,
) -> None:
    """Reclassify a BA correction using the Git ranges from the archived observation."""
    human: Changes = {}
    for r in event.repo_diff_ranges:
        if r["diff_uri"]:
            patch, files = _archived_patch(storage, event, r["repo_id"], r["diff_uri"])
            human.update(_human_edits(r["repo_id"], patch, files))
    _save_observation(db, task, event, storage, human, {}, clicked=clicked, clicked_at=clicked_at)


def reconcile(
    db: Session,
    task: HealingTask,
    snapshot: MrLifecycleSnapshot,
    host: CodeHostMrPort,
    storage: ObjectStoragePort,
    *,
    clicked: bool,
    clicked_at: datetime | None,
) -> bool:
    key = task.healing_task_id
    if (snapshot.repo_id, snapshot.mr_iid) != (task.repo_id, task.mr_iid):
        raise ConflictError("MR facts do not match the original task")
    previous = db.get(MrBackfillEvent, key)
    ranges, human, combined = _human(host, storage, snapshot, previous)
    primary = next((r for r in snapshot.repo_ranges if r.repo_id == task.repo_id), None)
    lifecycle = {
        **snapshot.model_dump(exclude={"repo_ranges"}),
        "mr_ref": f"{snapshot.repo_id}!{snapshot.mr_iid}",
        "failed_commit_sha": primary.failed_sha if primary else None,
        "green_commit_sha": primary.green_sha if primary else None,
        "merged_commit_sha": primary.merged_sha if primary else None,
        "repo_diff_ranges": ranges,
        "human_modified_files": _files(human),
        "human_net_diff_uri": combined,
    }
    event = previous or MrBackfillEvent(healing_task_id=key)
    return _save_observation(
        db, task, event, storage, human, lifecycle, clicked=clicked, clicked_at=clicked_at
    )


def sync_task(
    db: Session,
    key: str,
    ba: BaPlatformPort,
    host: CodeHostMrPort,
    storage: ObjectStoragePort,
) -> bool:
    task = db.get(HealingTask, key, with_for_update=True)
    if not task or not task.repo_id or not task.mr_iid:
        return False
    try:
        snapshot = host.get_mr_lifecycle(task.repo_id, task.mr_iid)
    except NotFoundError:
        return False  # Not visible at the code host yet. Revisit on the next scan.
    event = db.get(MrBackfillEvent, key)
    if event and (event.repo_id, event.mr_iid) == (task.repo_id, task.mr_iid):
        # BA ingestion also reconciles click corrections on existing observations.
        clicked, clicked_at = event.click_apply_event, event.click_apply_at
    else:
        bundle = ba.get_task_bundle(key)
        if (bundle.task.healing_task_id, bundle.task.repo_id, bundle.task.mr_iid) != (
            key,
            task.repo_id,
            task.mr_iid,
        ):
            raise ConflictError("BA click receipt does not match the archived MR")
        if task.ba_updated_at and bundle.task.ba_updated_at != task.ba_updated_at:
            return False  # Wait until the same BA revision is committed.
        clicked, clicked_at = bundle.click_apply_event, bundle.click_apply_at
    return reconcile(db, task, snapshot, host, storage, clicked=clicked, clicked_at=clicked_at)


def sync_mr_backfill(
    engine: Engine,
    ba: BaPlatformPort,
    host: CodeHostMrPort,
    storage: ObjectStoragePort,
    as_of: datetime,
) -> int:
    cutoff = as_of - timedelta(days=3)
    # A session lock spans the individual task commits. Late merges and reverts
    # remain discoverable indefinitely, independent of BA's pagination cursor.
    with engine.connect() as conn:
        conn.detach()
        with Session(conn) as db:
            with db.begin():
                if not db.scalar(select(func.pg_try_advisory_lock(func.hashtext(SYNC_MR_JOB)))):
                    return 0
                due = (
                    select(HealingTask.healing_task_id)
                    .where(
                        HealingTask.repo_id.is_not(None),
                        HealingTask.mr_iid.is_not(None),
                        func.coalesce(HealingTask.task_finished_at, HealingTask.task_started_at)
                        <= cutoff,
                    )
                    .order_by(HealingTask.healing_task_id)
                )
                keys = db.scalars(due).all()
            changed = 0
            first_failure = None
            for key in keys:
                try:
                    with db.begin():
                        changed += sync_task(db, key, ba, host, storage)
                except Exception as exc:
                    # Finish independent MRs before requesting a retry of the incomplete scan.
                    if first_failure is None:
                        first_failure = exc
            if first_failure is not None:
                raise first_failure
            return changed
