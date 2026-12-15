"""Exposure follows task release IDs. Global KB changes are separate time-varying facts."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.domains.collector.facade import visible_task_ids
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError
from bwd.kernel.models import AttributionCard, HealingTask, Release, Skill


class Switch(BaseModel):
    release_id: str | None
    activated_at: datetime
    snapshot_id: str


class Observation(BaseModel):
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


def observe(db: Session, who: TrustedCallerIdentity, r: Release, minimum: int) -> Observation:
    start = r.activated_at
    if not start or r.status != "completed":
        raise ConflictError("Only effective releases have a live window")
    end = min(start + timedelta(days=14), datetime.now(UTC))
    boundary = [start]
    switches = []
    changes = db.scalars(
        select(Release)
        .where(
            Release.status == "completed", Release.activated_at > start, Release.activated_at <= end
        )
        .order_by(Release.activated_at)
    )
    for row in changes:
        assert row.activated_at
        if row.skill_id == r.skill_id:
            boundary.append(row.activated_at)
            end = row.activated_at
            break
        if (row.precondition_receipt_json or {}).get("kb_changed"):
            owner = db.get(Skill, row.skill_id) if row.skill_id else None
            visible = not owner or who.can_read(owner.access_scope)
            switches.append(
                Switch(
                    release_id=row.release_id if visible else None,
                    activated_at=row.activated_at,
                    snapshot_id=row.target_snapshot_id,
                )
            )
            boundary.append(row.activated_at)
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
        total += 1
        families.add(task.lineage_id)
        products[task.product_id].add(task.lineage_id)
        categories[category or "unclassified"].add(task.lineage_id)
        if task.outer_final_status == "success":
            success.add(task.lineage_id)
        unqueried += int(task.case_source_type == "unqueried")
    return Observation(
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
