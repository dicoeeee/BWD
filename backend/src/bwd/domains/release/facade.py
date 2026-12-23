"""Durable release orchestration. The partial unique index spans transaction boundaries."""

from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.db import session_factory
from bwd.kernel.errors import BwdError, ConflictError, ForbiddenError
from bwd.kernel.models import Release, Skill

from ._internal import activation, kb_guard, policy, records
from ._internal.observation import Observation, observe
from ._internal.types import (
    Active,
    ActiveSkill,
    Candidate,
    Eligibility,
    ManualConfirmation,
    Publish,
    ReleaseView,
    Rollback,
    Services,
)

__all__ = [
    "candidate_release",
    "Active",
    "Candidate",
    "ManualConfirmation",
    "Eligibility",
    "Observation",
    "Publish",
    "Releases",
    "ReleaseView",
    "Rollback",
    "Services",
]


def reviewer(who: TrustedCallerIdentity) -> None:
    if not who.is_bwd_reviewer:
        raise ForbiddenError("Reviewer required")


def acquire(db: Session, row: Release) -> None:
    db.add(row)
    try:
        db.flush()
    except IntegrityError as exc:
        if (
            getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            == "idx_releases_single_open"
        ):
            raise ConflictError("Another release is open") from exc
        raise
    records.event(db, row, "lock_acquired", operation=row.pending_operation)
    records.registry_lock(db)
    db.expire_all()


class Releases:
    def __init__(self, engine: Engine, services: Services) -> None:
        self.sessions = session_factory(engine)
        self.svc = services

    def listing(self, who: TrustedCallerIdentity, key: str | None) -> list[ReleaseView]:
        with self.sessions() as db:
            query = select(Release).order_by(Release.created_at.desc())
            if key is not None:
                records.skill(db, who, key)
                query = query.where(Release.skill_id == key)
            grants = {s.skill_id for s in db.scalars(select(Skill)) if who.can_read(s.access_scope)}
            return [
                records.view(db, self.svc, who, r)
                for r in db.scalars(query)
                if r.skill_id is None or r.skill_id in grants
            ]

    def get(self, who: TrustedCallerIdentity, key: str) -> ReleaseView:
        with self.sessions() as db:
            return records.view(db, self.svc, who, records.load(db, who, key))

    def active(self, who: TrustedCallerIdentity, key: str | None) -> Active:
        with self.sessions() as db:
            if key is not None:
                records.skill(db, who, key)
            items = []
            for s in db.scalars(
                select(Skill).where(Skill.status == "active").order_by(Skill.skill_id)
            ):
                if not who.can_read(s.access_scope) or (key and s.skill_id != key):
                    continue
                try:
                    live = self.svc.platform.get_active_version(s.platform_a_name)
                except activation.UNCERTAIN:
                    live = None
                latest = next(iter(policy.history(db, s.skill_id)), None)
                matches = (
                    latest
                    and live
                    and latest.target_skill_version == live.active_version
                    and latest.target_enterprise_bundle_sha256
                    == live.active_enterprise_bundle_sha256
                )
                items.append(
                    ActiveSkill(
                        skill_id=s.skill_id,
                        platform_a_name=s.platform_a_name,
                        release_id=latest.release_id if latest and matches else None,
                        live=live,
                    )
                )
            return Active(snapshot_id=records.active(db), skills=items)

    def observation(self, who: TrustedCallerIdentity, key: str) -> Observation:
        with self.sessions() as db:
            return observe(db, who, records.load(db, who, key), self.svc.min_lineages)

    def eligibility(self, who: TrustedCallerIdentity, key: str) -> Eligibility:
        with self.sessions() as db:
            batch = policy.manifest(db, who, key)
            try:
                if db.scalar(
                    select(Release.release_id).where(
                        Release.status.in_(["pending", "kb_switched", records.PAUSED])
                    )
                ):
                    raise ConflictError("Another release is open")
                policy.verify(db, self.svc, who, batch)
            except (BwdError, ValueError, OSError) as error:
                reason = error.message if isinstance(error, BwdError) else "Cannot verify candidate"
                return Eligibility(eligible=False, reasons=[reason])
            return Eligibility(eligible=True, reasons=[])

    def publish(self, who: TrustedCallerIdentity, q: Publish) -> ReleaseView:
        reviewer(who)
        failure = None
        with self.sessions.begin() as db:
            r = policy.plan(db, who, q)
            acquire(db, r)
            try:
                if r.skill_id is not None:
                    assert r.batch_run_id
                    b = self.svc.evaluation.refresh_batch(db, r.batch_run_id)
                    policy.verify(db, self.svc, who, b, r)
                else:
                    kb_guard.verify(db, self.svc, who, r, q)
            except (BwdError, ValueError, OSError) as exc:
                reason = (
                    exc.message if isinstance(exc, BwdError) else "Cannot verify release evidence"
                )
                failure = ConflictError(reason, detail={"release_id": r.release_id})
                records.fail(db, r, reason)
        if failure:
            raise failure
        return self._drive(who, r.release_id, publishing=True)

    def rollback(self, who: TrustedCallerIdentity, key: str, q: Rollback) -> ReleaseView:
        reviewer(who)
        with self.sessions.begin() as db:
            source = records.load(db, who, key)
            r = policy.rollback_plan(db, who, source, q)
            acquire(db, r)
            # A newer KB switch may have committed between planning and lock acquisition.
            if q.expected_snapshot_id is not None and records.active(db) != q.expected_snapshot_id:
                raise ConflictError("KB snapshot changed. Confirm compatibility again.")
            records.event(
                db,
                r,
                "rollback_started",
                reverted_release_id=key,
                kb_preserved=records.receipt(r)["kb_preserved"],
            )
            chain = policy.history(db, source.skill_id, kb=source.skill_id is None)
            if not chain or chain[0] != source or not activation.start_ok(db, self.svc, r):
                records.pause(db, r, "Rollback start state drifted or is in flight")
                db.flush()
                return records.view(db, self.svc, who, r)
        return self._drive(who, r.release_id)

    def resume(self, who: TrustedCallerIdentity, key: str) -> ReleaseView:
        reviewer(who)
        return self._drive(who, key)

    def _drive(
        self, who: TrustedCallerIdentity, key: str, *, publishing: bool = False
    ) -> ReleaseView:
        # A changed KB must be committed before contacting Platform A. Re-lock and
        # re-query after that commit, including on concurrent process recovery.
        for step in range(2):
            with self.sessions.begin() as db:
                records.registry_lock(db)
                r = records.load(db, who, key, lock=True)
                if r.status not in ("pending", "kb_switched"):
                    if step:
                        return records.view(db, self.svc, who, r)
                    raise ConflictError("Only interrupted switches can be resumed")
                activation.dispatch(db, self.svc, r, who, publishing=publishing)
                if r.status not in ("kb_switched", "failed"):
                    db.flush()
                    return records.view(db, self.svc, who, r)
            if r.status == "failed":
                raise ConflictError("Release gate changed", detail={"release_id": key})
        raise ConflictError("Unresolved switch")

    def confirm(
        self, who: TrustedCallerIdentity, key: str, decision: ManualConfirmation
    ) -> ReleaseView:
        reviewer(who)
        with self.sessions.begin() as db:
            records.registry_lock(db)
            r = records.load(db, who, key, lock=True)
            activation.decide(db, self.svc, r, who, decision)
            db.flush()
            db.refresh(r)
            return records.view(db, self.svc, who, r)


def candidate_release(db: Session, skill_id: str, tag: str) -> str | None:
    """An in-flight or completed activation must be handled through its release record."""
    return db.scalar(
        select(Release.release_id)
        .where(
            Release.skill_id == skill_id,
            Release.target_skill_version == tag,
            Release.release_kind == "standard",
            Release.status.in_(("pending", "kb_switched", "PENDING_MANUAL_CONFIRM", "completed")),
        )
        .order_by(Release.created_at.desc(), Release.release_id.desc())
        .limit(1)
    )
