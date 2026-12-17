"""Exposure follows task release IDs. Global KB changes are separate time-varying facts."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bwd.domains.collector.facade import visible_task_ids
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError
from bwd.kernel.models import AttributionCard, HealingTask, Release, ReleaseAuditEvent, Skill


class Switch(BaseModel):
    release_id: str | None
    activated_at: datetime
    snapshot_id: str


class ExposureDay(BaseModel):
    started_at: datetime
    tasks: int = 0
    successful_tasks: int = 0


class Observation(BaseModel):
    daily: list[ExposureDay]
    release_id: str
    activated_at: datetime
    observation_end: datetime
    net_exposure_days: float
    task_count: int
    effective_lineages: int
    successful_lineages: int
    unqueried_count: int
    unqueried_ratio: float | None
    mismatch_count: int
    excluded_mismatches: int
    mismatch_alert: bool
    low_sample_warning: bool
    min_lineages: int
    kb_confounding_events: list[Switch]
    lineages_by_product: dict[str, int]
    lineages_by_category: dict[str, int]


def kb_timeline(
    db: Session, who: TrustedCallerIdentity, start: datetime, end: datetime
) -> list[Switch]:
    # The KB commit can precede Skill activation by hours, or outlive a crash.
    # Read one event per switch, preferring the timestamp frozen in its receipt.
    rows = db.execute(
        select(Release, Skill.access_scope, func.min(ReleaseAuditEvent.created_at))
        .outerjoin(Skill, Release.skill_id == Skill.skill_id)
        .outerjoin(
            ReleaseAuditEvent,
            (ReleaseAuditEvent.release_id == Release.release_id)
            & (ReleaseAuditEvent.event_type == "kb_switched"),
        )
        .where(
            Release.expected_old_snapshot_id.is_distinct_from(Release.target_snapshot_id),
            Release.completed_at.is_(None) | (Release.completed_at > start),
        )
        .group_by(Release.release_id, Skill.access_scope)
    )
    switches = []
    for row, scope, audited_at in rows:
        proof = row.kb_switch_receipt or {}
        stamp = proof.get("switched_at")
        switched: datetime | None = datetime.fromisoformat(stamp) if stamp else audited_at
        if not switched and row.status == "completed":
            # Recorded history predating timestamped switch receipts.
            if (row.precondition_receipt_json or {}).get("kb_changed"):
                switched = row.activated_at
        if not switched:
            continue
        visible = row.skill_id is None or who.can_read(scope)
        key = row.release_id if visible else None
        if start < switched < end:
            switches.append(
                Switch(release_id=key, activated_at=switched, snapshot_id=row.target_snapshot_id)
            )
        # Compensation and completed_at are committed in the same transaction.
        restored = row.completed_at
        if (
            row.status in ("rolled_back_auto", "rolled_back_manual")
            and restored
            and start < restored < end
            and row.expected_old_snapshot_id is not None
        ):
            switches.append(
                Switch(
                    release_id=key, activated_at=restored, snapshot_id=row.expected_old_snapshot_id
                )
            )
    return sorted(switches, key=lambda change: change.activated_at)


def observe(db: Session, who: TrustedCallerIdentity, r: Release, minimum: int) -> Observation:
    start = r.activated_at
    if not start or r.status != "completed":
        raise ConflictError("Only effective releases have a live window")
    end = min(start + timedelta(days=14), datetime.now(UTC))
    boundary = [start]
    successor = db.scalar(
        select(func.min(Release.activated_at)).where(
            Release.skill_id == r.skill_id,
            Release.status == "completed",
            Release.activated_at > start,
            Release.activated_at <= end,
        )
    )
    if successor:
        end = successor
        boundary.append(end)
    switches = kb_timeline(db, who, start, end)
    boundary.extend(change.activated_at for change in switches)
    tasks = db.execute(
        select(HealingTask, AttributionCard.primary_category)
        .outerjoin(AttributionCard, HealingTask.healing_task_id == AttributionCard.healing_task_id)
        .where(
            HealingTask.release_id == r.release_id,
            HealingTask.task_started_at >= start,
            HealingTask.task_started_at < end,
            HealingTask.healing_task_id.in_(visible_task_ids(who)),
        )
        .order_by(HealingTask.task_started_at)
    )
    daily = [
        ExposureDay(started_at=start + timedelta(days=i))
        for i in range(14)
        if start + timedelta(days=i) < end
    ]
    snapshot = r.target_snapshot_id
    index = total = excluded = mismatches = unqueried = 0
    families: set[str] = set()
    success: set[str] = set()
    products = defaultdict[str, set[str]](set)
    categories = defaultdict[str, set[str]](set)
    for task, category in tasks:
        at = task.task_started_at
        while index < len(switches) and switches[index].activated_at <= at:
            snapshot = switches[index].snapshot_id
            index += 1
        mismatch = r.skill_id is not None and (
            task.skill_version != r.target_skill_version or task.skill_id != r.skill_id
        )
        if task.bwd_snapshot_id != snapshot and (
            task.bwd_snapshot_id or task.case_source_type not in ("corp_wiki", "unqueried")
        ):
            mismatch = True
        if mismatch:
            if any(abs(at - t) <= timedelta(minutes=30) for t in boundary):
                excluded += 1
                continue
            mismatches += 1
        day = daily[(at - start).days]
        day.tasks += 1
        day.successful_tasks += int(task.outer_final_status == "success")
        total += 1
        families.add(task.lineage_id)
        products[task.product_id].add(task.lineage_id)
        categories[category or "unclassified"].add(task.lineage_id)
        if task.outer_final_status == "success":
            success.add(task.lineage_id)
        unqueried += int(task.case_source_type == "unqueried")
    return Observation(
        daily=daily,
        release_id=r.release_id,
        activated_at=start,
        observation_end=end,
        net_exposure_days=max(0, (end - start).total_seconds() / 86400),
        task_count=total,
        effective_lineages=len(families),
        successful_lineages=len(success),
        unqueried_count=unqueried,
        unqueried_ratio=unqueried / total if total else None,
        excluded_mismatches=excluded,
        mismatch_count=mismatches,
        mismatch_alert=bool(mismatches),
        min_lineages=minimum,
        low_sample_warning=len(families) < minimum,
        kb_confounding_events=switches,
        lineages_by_product={k: len(v) for k, v in products.items()},
        lineages_by_category={k: len(v) for k, v in categories.items()},
    )
