"""Replay recorded demo history without dispatching new trials or creating extra tasks."""

from datetime import UTC, datetime
from typing import Any

from seed_multi_skill import BATCH, PROPOSAL
from seed_ownership import collision, require_owner, write_owned
from seed_registry import LOCAL
from sqlalchemy import Connection, case, delete, func, insert, select, update
from sqlalchemy.orm import Session

from bwd.apps.bootstrap import seed_platform
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.models import (
    HealingRound,
    HealingTask,
    ImprovementProposal,
    KbSnapshot,
    MrBackfillEvent,
    Release,
    ReleaseAuditEvent,
    Skill,
)
from bwd.kernel.settings import Settings
from bwd.kernel.skills import DEFAULT_SKILL
from bwd.ports.platform_a import PlatformAActiveState

IDS = ("rel-001", "rel-002", "rel-003", "rel-004", "rel-005")
DATES = [
    datetime(2026, m, d, tzinfo=UTC) for m, d in ((10, 25), (10, 26), (11, 15), (11, 17), (11, 18))
]


def preflight_releases(conn: Connection, reset: bool) -> None:
    conn.exec_driver_sql("LOCK TABLE releases IN SHARE ROW EXCLUSIVE MODE")
    with Session(conn) as db:
        for row in db.scalars(select(Release).where(Release.release_id.in_(IDS))):
            require_owner(conn, "release", row.release_id, row.created_at)
        history = list(db.scalars(select(Release).where(Release.release_id.not_in(IDS))))
        demo = {
            r.release_id
            for r in history
            if r.batch_run_id == BATCH and r.skill_id == LOCAL and r.proposal_ids == [PROPOSAL]
        }
        demo.update(
            r.release_id
            for r in history
            if r.release_kind == "rollback"
            and (r.precondition_receipt_json or {}).get("reverted_release_id") in demo
        )
        for row in history:
            if row.release_id not in demo and (
                row.pending_operation
                or (
                    reset
                    and (
                        row.skill_id in (LOCAL, DEFAULT_SKILL)
                        or row.rolled_back_to_release_id in demo
                    )
                )
            ):
                raise collision(row.release_id)
    if reset and demo:
        conn.execute(delete(ReleaseAuditEvent).where(ReleaseAuditEvent.release_id.in_(demo)))
        conn.execute(
            delete(Release).where(Release.release_id.in_(demo), Release.release_kind == "rollback")
        )
        conn.execute(delete(Release).where(Release.release_id.in_(demo)))
        conn.execute(
            update(ImprovementProposal)
            .where(ImprovementProposal.proposal_id == PROPOSAL)
            .values(status="s8b_verified")
        )


def backfill(conn: Connection, keys: list[str], snap: str, reset: bool) -> None:
    if not reset and conn.scalar(select(Release.release_id).where(Release.release_id == "rel-002")):
        return
    at = HealingTask.task_started_at
    conn.execute(
        update(HealingTask)
        .where(HealingTask.healing_task_id.in_(keys), HealingTask.skill_id == DEFAULT_SKILL)
        .values(
            release_id=case(
                (at < DATES[2], "rel-002"), (at < DATES[3], "rel-003"), else_="rel-004"
            ),
            skill_version=case(
                ((at >= DATES[2]) & (at < DATES[3]), "demo-rehearsal"), else_="demo-1"
            ),
            bwd_snapshot_id=case(
                (HealingTask.case_source_type.in_(["bwd_kb", "dual"]), snap), else_=None
            ),
        )
    )


def seed_releases(
    conn: Connection,
    settings: Settings,
    snap: str,
    baseline: dict[str, Any],
    keys: list[str],
    reset: bool,
) -> None:
    backfill(conn, keys, snap, reset)
    root = settings.fixtures_dir / "mini_skill_repo"
    default = compute_tree_digest(root, packaged=True)
    generic = compute_tree_digest(root / "skills" / DEFAULT_SKILL)
    states = {}
    local = baseline["skill_download_config"]["candidate_tag"]
    versions = [None, "demo-1", "demo-rehearsal", "demo-1", local]
    for i, key in enumerate(IDS):
        kind = ["kb_cold_start", "standard", "standard", "rollback", "standard"][i]
        when = DATES[i]
        skill_id = (LOCAL if i == 4 else DEFAULT_SKILL) if i else None
        prior = versions[i - 1] if i in (2, 3) else None
        version = versions[i]
        digest = (baseline["enterprise_bundle_sha256"] if i == 4 else default) if i else None
        old = snap if i else None
        proof: dict[str, Any] = dict(
            recording="demo-12",
            kb_changed=not i,
            pre=dict(
                snapshot_id=old,
                skill_version=prior,
                enterprise_bundle_sha256=default if prior else None,
            ),
            post=dict(snapshot_id=snap, skill_version=version, enterprise_bundle_sha256=digest),
        )
        platform = None
        if skill_id and version and digest:
            with Session(conn) as db:
                owner = db.get_one(Skill, skill_id)
                refs = dict(
                    verified_ref=owner.verified_ref,
                    verified_enterprise_ref=owner.verified_enterprise_ref,
                )
                proof.update(
                    target_refs=refs, previous_refs=refs, platform_a_name=owner.platform_a_name
                )
                states[owner.platform_a_name] = PlatformAActiveState(
                    active_version=version, active_enterprise_bundle_sha256=digest
                )
                platform = states[owner.platform_a_name].model_dump()
        if i == 3:
            proof["reverted_release_id"] = "rel-003"
        fields = dict(
            release_id=key,
            skill_id=skill_id,
            release_kind=kind,
            status="completed",
            pending_operation=None,
            created_by="demo-12",
            created_at=when,
            activated_at=when,
            completed_at=when,
            target_snapshot_id=snap,
            expected_old_snapshot_id=old,
            expected_old_skill_version=prior,
            target_skill_version=version,
            target_enterprise_bundle_sha256=digest,
            target_generic_skill_sha256=(baseline["generic_skill_sha256"] if i == 4 else generic)
            if i
            else None,
            precondition_receipt_json=proof,
            platform_a_receipt=platform,
            is_kb_only=not i,
            kb_switch_receipt=None if i else {"previous": None, "target": snap},
            rolled_back_to_release_id="rel-002" if i == 3 else None,
        )
        write_owned(conn, "releases", "release", fields, reset=reset)
        if not conn.scalar(
            select(ReleaseAuditEvent.event_id).where(ReleaseAuditEvent.release_id == key)
        ):
            conn.execute(
                insert(ReleaseAuditEvent).values(
                    release_id=key,
                    event_type="completed",
                    created_at=when,
                    detail_json={"recording": "demo-12"},
                )
            )
    conn.execute(
        update(KbSnapshot)
        .where(KbSnapshot.snapshot_id == snap, KbSnapshot.is_active_release)
        .values(linked_release_id="rel-001")
    )
    seed_platform(settings, states, reset)


def collector_counts(db: Session, keys: list[str]) -> tuple[int, int, list[int]]:
    week = func.date_trunc("week", func.timezone("UTC", HealingTask.task_started_at))
    weeks = db.scalars(
        select(func.count())
        .select_from(HealingTask)
        .where(HealingTask.healing_task_id.in_(keys))
        .group_by(week)
        .order_by(week)
    )
    rounds = db.execute(
        select(func.count()).select_from(HealingRound).where(HealingRound.healing_task_id.in_(keys))
    ).scalar_one()
    mrs = db.execute(
        select(func.count())
        .select_from(MrBackfillEvent)
        .where(MrBackfillEvent.healing_task_id.in_(keys))
    ).scalar_one()
    return rounds, mrs, list(weeks)
