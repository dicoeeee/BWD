"""Durable release receipts and the single transaction that makes a release effective."""

import logging
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import BwdError, ConflictError, NotFoundError
from bwd.kernel.models import KbSnapshot, Release, ReleaseAuditEvent, Skill, SyncCursor
from bwd.kernel.skills import SKILL_REGISTRY_LOCK
from bwd.ports.platform_a import PlatformAActiveState

from .types import Event, ReleaseView, Services
from .visibility import project

PAUSED = "PENDING_MANUAL_CONFIRM"
log = logging.getLogger(__name__)


class RegistrationDrift(ConflictError):
    """The activated package no longer belongs to the registered Skill."""


def registry_lock(db: Session) -> None:
    db.execute(select(func.pg_advisory_xact_lock_shared(func.hashtext(SKILL_REGISTRY_LOCK))))


def skill(db: Session, who: TrustedCallerIdentity, key: str) -> Skill:
    row = db.get(Skill, key)
    if not row or not who.can_read(row.access_scope):
        raise NotFoundError("Unknown Skill")
    return row


def load(db: Session, who: TrustedCallerIdentity, key: str, *, lock: bool = False) -> Release:
    row = db.get(Release, key, with_for_update=lock)
    if not row:
        raise NotFoundError("Unknown release")
    if row.skill_id:
        skill(db, who, row.skill_id)
    return row


def view(db: Session, svc: Services, who: TrustedCallerIdentity, row: Release) -> ReleaseView:
    data = ReleaseView.model_validate(row, from_attributes=True)
    events = db.scalars(
        select(ReleaseAuditEvent)
        .where(ReleaseAuditEvent.release_id == row.release_id)
        .order_by(ReleaseAuditEvent.event_id)
    )
    data.audit_events = [Event.model_validate(e, from_attributes=True) for e in events]
    return project(db, svc, who, row, data)


def event(db: Session, r: Release, kind: str, **details: Any) -> None:
    db.add(
        ReleaseAuditEvent(
            release_id=r.release_id,
            event_type=kind,
            detail_json=details,
            created_at=datetime.now(UTC),
        )
    )


def new(who: TrustedCallerIdentity, kind: str, **kwargs: Any) -> Release:
    return Release(
        release_id="rel-" + uuid4().hex,
        release_kind=kind,
        created_by=who.user_id,
        pending_operation="rollback" if kind == "rollback" else "activate",
        status="pending",
        **kwargs,
    )


def active(db: Session) -> str | None:
    return db.scalar(select(KbSnapshot.snapshot_id).where(KbSnapshot.is_active_release))


def snapshot(db: Session, key: str | None) -> KbSnapshot:
    row = db.get(KbSnapshot, key) if key else None
    if not row or row.build_status != "ready":
        raise ConflictError("Expected a ready snapshot")
    return row


def receipt(r: Release) -> dict[str, Any]:
    if not r.precondition_receipt_json:
        raise ConflictError("Missing frozen release evidence")
    return r.precondition_receipt_json


def repository(owner: Skill) -> dict[str, str | bool | None]:
    return dict(
        source_repo_id=owner.git_repo_id,
        skill_dir=owner.skill_dir,
        enterprise_repo_id=owner.enterprise_repo_id,
        layered=owner.enterprise_repo_id is not None,
    )


def refs(s: Skill) -> dict[str, str | None]:
    return dict(verified_ref=s.verified_ref, verified_enterprise_ref=s.verified_enterprise_ref)


def registration_matches(owner: Skill, r: Release) -> bool:
    proof = receipt(r)
    return (
        owner.status == "active"
        and owner.platform_a_name == proof["platform_a_name"]
        and repository(owner) == proof.get("skill_repository")
        and refs(owner) == proof["previous_refs"]
    )


def freeze(r: Release, old_digest: str | None = None, **more: Any) -> None:
    pre = dict(
        skill_version=r.expected_old_skill_version,
        enterprise_bundle_sha256=old_digest,
        snapshot_id=r.expected_old_snapshot_id,
    )
    post = dict(
        skill_version=r.target_skill_version,
        enterprise_bundle_sha256=r.target_enterprise_bundle_sha256,
        snapshot_id=r.target_snapshot_id,
    )
    r.precondition_receipt_json = dict(
        pre=pre, post=post, kb_changed=r.expected_old_snapshot_id != r.target_snapshot_id, **more
    )
    r.is_kb_only = r.skill_id is None or (
        pre["skill_version"] == post["skill_version"]
        and pre["enterprise_bundle_sha256"] == post["enterprise_bundle_sha256"]
    )


def matches(state: PlatformAActiveState, goal: dict[str, object]) -> bool:
    return (
        state.active_version == goal["skill_version"]
        and state.active_enterprise_bundle_sha256 == goal["enterprise_bundle_sha256"]
    )


def switch(db: Session, r: Release, *, reverse: bool = False) -> None:
    old, new = r.expected_old_snapshot_id, r.target_snapshot_id
    if reverse:
        old, new = new, old
    live = active(db)
    if live not in (old, new):
        raise ConflictError("Unexpected global KB state")
    if live != new:
        if new is not None:
            snapshot(db, new)
        db.execute(
            update(KbSnapshot).where(KbSnapshot.snapshot_id == old).values(is_active_release=False)
        )
        if new is not None:
            db.execute(
                update(KbSnapshot)
                .where(KbSnapshot.snapshot_id == new)
                .values(is_active_release=True)
            )
    if old != new:
        if reverse:
            r.kb_switch_receipt = {**(r.kb_switch_receipt or {}), "compensated_to": new}
        elif not r.kb_switch_receipt:
            r.kb_switch_receipt = dict(
                previous=old, target=new, switched_at=datetime.now(UTC).isoformat()
            )
            event(db, r, "kb_switched", **r.kb_switch_receipt)


def finish(db: Session, r: Release, svc: Services) -> None:
    if active(db) != r.target_snapshot_id:
        pause(db, r, "KB drifted while waiting for Platform A")
        return
    # Keep the observed online state. Roll back every local completion write if
    # Workbench cannot accept the receipt, including any partial callback writes.
    try:
        with db.begin_nested():
            _complete(db, r, svc)
    except RegistrationDrift as error:
        if r.manual_decision_action:
            raise
        pause(db, r, error.message)
    except BwdError as error:
        if r.manual_decision_action:
            raise ConflictError("Repair Workbench before confirming the release") from error
        pause(db, r, "Workbench receipt conflict after activation")


def _complete(db: Session, r: Release, svc: Services) -> None:
    proof = receipt(r)
    now = datetime.now(UTC)
    # The app callback takes the transaction-scoped Workbench lock. S8b holds
    # that lock while a second connection composes KB, so it must always come
    # before the compose lock here. All writes remain in the same savepoint.
    r.activated_at = r.completed_at = now
    r.status = "completed"
    r.pending_operation = None
    event(db, r, "completed", kb_preserved=proof.get("kb_preserved", False))
    db.flush()
    svc.notify(db, r)
    if proof["kb_changed"]:
        target = snapshot(db, r.target_snapshot_id)
        target.snapshot_type = "released"
        target.linked_release_id = r.release_id
        db.execute(select(func.pg_advisory_xact_lock(func.hashtext("bwd:kb:compose"))))
        db.merge(SyncCursor(job_name="kb.compose", cursor=r.target_snapshot_id, updated_at=now))
    if r.skill_id is not None:
        owner = db.get_one(Skill, r.skill_id, with_for_update=True, populate_existing=True)
        if not registration_matches(owner, r):
            raise RegistrationDrift("Skill registration drift after activation")
        target_refs = proof["target_refs"]
        owner.verified_ref = target_refs["verified_ref"]
        owner.verified_enterprise_ref = target_refs["verified_enterprise_ref"]
        owner.updated_at = now


def fail(db: Session, r: Release, reason: str) -> None:
    r.status = "failed"
    r.pending_operation = None
    r.completed_at = datetime.now(UTC)
    event(db, r, "failed", reason=reason)


def pause(db: Session, r: Release, reason: str) -> None:
    r.status = PAUSED
    r.manual_confirm_reason = reason
    event(db, r, "manual_confirm_paused", reason=reason, operation=r.pending_operation)
    log.error(
        "manual_confirm_paused: %s (%s)",
        reason,
        r.pending_operation,
        extra={"release_id": r.release_id, "snapshot_id": r.target_snapshot_id},
    )


def compensate(db: Session, r: Release, *, manual: bool = False) -> None:
    if not manual and active(db) not in (r.expected_old_snapshot_id, r.target_snapshot_id):
        pause(db, r, "Cannot compensate an unrelated global KB snapshot")
        return
    switch(db, r, reverse=True)
    r.status = "rolled_back_manual" if manual else "rolled_back_auto"
    r.completed_at = datetime.now(UTC)
    r.pending_operation = None
    if not manual:
        event(db, r, "rolled_back_auto")
