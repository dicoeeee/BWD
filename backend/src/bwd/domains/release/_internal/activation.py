"""Resolve the two possible online states. Ambiguity retains the durable exclusion."""

from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.errors import BwdError, ConflictError, PlatformATerminalError
from bwd.kernel.models import Release, Skill
from bwd.kernel.skills import check_tree_path
from bwd.ports.platform_a import PlatformAActiveState

from .kb_guard import recheck_wiki
from .policy import revalidate
from .records import (
    PAUSED,
    active,
    compensate,
    event,
    fail,
    finish,
    matches,
    pause,
    receipt,
    registration_matches,
    switch,
)
from .types import Candidate, ManualConfirmation, Services

UNCERTAIN = (BwdError, OSError)


def query(svc: Services, r: Release) -> PlatformAActiveState | None:
    name = receipt(r)["platform_a_name"]
    try:
        return svc.platform.get_active_version(name)
    except UNCERTAIN:
        return None


def unchanged(db: Session, r: Release) -> bool:
    return r.skill_id is None or registration_matches(db.get_one(Skill, r.skill_id), r)


def start_ok(db: Session, svc: Services, r: Release) -> bool:
    if active(db) != r.expected_old_snapshot_id:
        return False
    if r.skill_id is None:
        return True
    if not unchanged(db, r):
        return False
    live = query(svc, r)
    return live is not None and not live.in_flight and matches(live, receipt(r)["pre"])


def invoke(svc: Services, r: Release) -> PlatformAActiveState:
    proof = receipt(r)
    name = proof["platform_a_name"]
    assert r.target_skill_version and r.expected_old_skill_version
    if r.pending_operation == "rollback":
        return svc.platform.rollback_to_version(
            name, r.target_skill_version, r.expected_old_skill_version
        )
    if r.pending_operation != "activate":
        raise ConflictError("Missing activation intent")
    c = Candidate.model_validate(proof["candidate"])
    with svc.kb.git.open_worktree(c.candidate_repo, c.candidate_commit) as tree:
        check_tree_path(tree, c.package_root)
        path = tree / c.package_root
        if compute_tree_digest(path, packaged=True) != r.target_enterprise_bundle_sha256:
            raise ConflictError("Candidate package no longer matches S8b")
        return svc.platform.upload_and_activate(
            name, c.candidate_tag, path, c.enterprise_bundle_sha256, proof["idempotency_key"]
        )


def dispatch(
    db: Session, svc: Services, r: Release, who: TrustedCallerIdentity, *, publishing: bool
) -> None:
    """Row lock held across query, conditional switch and local completion."""
    proof = receipt(r)
    if r.pending_operation not in ("activate", "rollback") or (
        r.pending_operation == "rollback"
    ) != (r.release_kind == "rollback"):
        raise ConflictError("Missing operation")
    if active(db) not in (r.expected_old_snapshot_id, r.target_snapshot_id) or not unchanged(db, r):
        pause(db, r, "KB or Skill registration drift")
        return
    if r.skill_id is None:
        if r.release_kind == "kb_cold_start" and active(db) != r.target_snapshot_id:
            try:
                recheck_wiki(db, svc, who, r)
            except (BwdError, OSError, ValueError) as exc:
                fail(
                    db,
                    r,
                    exc.message if isinstance(exc, BwdError) else "Cannot verify Wiki evidence",
                )
                return
        switch(db, r)
        finish(db, r, svc)
        return
    live = query(svc, r)
    if live is None or live.in_flight:
        # With a KB change, pending proves the upload could not have started.
        # Skill-only recovery can still be pending after a lost upload response.
        if (
            live is not None
            and r.pending_operation == "activate"
            and r.status == "pending"
            and not r.kb_switch_receipt
            and not r.platform_a_receipt
            and (publishing or proof["kb_changed"])
            and matches(live, proof["pre"])
            and active(db) == r.expected_old_snapshot_id
        ):
            fail(db, r, "Platform A busy before activation")
        else:
            pause(db, r, "Platform A unavailable or transition in flight")
        return
    at_target = matches(live, proof["post"])
    at_baseline = matches(live, proof["pre"])
    if not at_target and (not at_baseline or r.is_kb_only):
        pause(db, r, "Unexpected active version or digest")
        return
    # Completion of an already effective release must survive subsequent gate changes.
    # Even a matching package still needs admission if the KB has not switched.
    if r.release_kind == "standard" and (not at_target or active(db) != r.target_snapshot_id):
        try:
            revalidate(db, svc, who, r)
        except (BwdError, OSError, ValueError) as exc:
            reason = exc.message if isinstance(exc, BwdError) else "Cannot revalidate release"
            if at_baseline and active(db) == r.expected_old_snapshot_id:
                fail(db, r, reason)
            else:
                pause(db, r, reason)
            return
    if at_target:
        r.platform_a_receipt = live.model_dump()
        switch(db, r)
        event(db, r, "platform_a_activated", reconciled=True)
        finish(db, r, svc)
        return
    if r.status == "pending" and proof["kb_changed"]:
        switch(db, r)
        r.status = "kb_switched"
        return
    if active(db) != r.target_snapshot_id:
        pause(db, r, "KB no longer on target after switch")
        return
    try:
        actual = invoke(svc, r)
    except PlatformATerminalError:
        r.platform_a_receipt = {"terminal_failure": True}
        compensate(db, r)
        return
    except (BwdError, OSError, ValueError):
        result = query(svc, r)
        r.platform_a_receipt = result.model_dump() if result else {"query_failed": True}
        event(db, r, "platform_a_timeout_queried", **r.platform_a_receipt)
        if result is None or result.in_flight:
            pause(db, r, "Platform A response lost and activation unresolved")
            return
        if matches(result, proof["pre"]):
            compensate(db, r)
            return
        actual = result
    r.platform_a_receipt = actual.model_dump()
    if not matches(actual, proof["post"]) or actual.in_flight:
        pause(db, r, "Unexpected Platform A version or digest")
    else:
        event(db, r, "platform_a_activated")
        finish(db, r, svc)


def decide(
    db: Session, svc: Services, r: Release, who: TrustedCallerIdentity, body: ManualConfirmation
) -> None:
    actor = who.user_id
    if r.status != PAUSED:
        if r.manual_decision_action == body.action:
            return
        raise ConflictError("No matching pending decision")
    operation = r.pending_operation
    if operation not in ("activate", "rollback") or (operation == "rollback") != (
        r.release_kind == "rollback"
    ):
        raise ConflictError("Invalid manual operation")
    complete = body.action == "complete_release"
    goal = receipt(r)["post" if complete else "pre"]
    if not unchanged(db, r):
        raise ConflictError("Restore the Skill registration first")
    if r.skill_id is not None:
        observed = query(svc, r)
        state = observed or body.verified_platform
        if state is None or state.in_flight or not matches(state, goal):
            raise ConflictError("Verify the requested terminal Platform A version and digest")
        r.platform_a_receipt = state.model_dump() | {"human_verified": observed is None}
    elif body.verified_platform is not None:
        raise ConflictError("Unexpected platform evidence on pure KB release")
    if complete and active(db) != r.target_snapshot_id:
        if r.release_kind == "standard":
            revalidate(db, svc, who, r)
        elif r.release_kind == "kb_cold_start":
            recheck_wiki(db, svc, who, r)
    won = db.scalar(
        update(Release)
        .where(
            Release.release_id == r.release_id,
            Release.status == PAUSED,
            Release.pending_operation == operation,
            Release.manual_decision_action.is_(None),
        )
        .values(
            manual_decision_by=actor,
            manual_decision_action=body.action,
            manual_decision_at=datetime.now(UTC),
        )
        .returning(Release.release_id)
    )
    if not won:
        raise ConflictError("Manual decision changed concurrently")
    event(db, r, "manual_confirm_decided", action=body.action, operation=operation, actor=actor)
    if complete:
        switch(db, r)
        finish(db, r, svc)
    else:
        compensate(db, r, manual=True)
