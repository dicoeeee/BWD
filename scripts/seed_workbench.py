"""Attach the curated demo library and example grades to the real collector archive."""

import re
from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from bwd.domains.workbench.facade import ANALYSIS_WEEK_JOB, Workbench, pattern_origin
from bwd.kernel.models import (
    AttributionCard,
    HealingTask,
    ImprovementProposal,
    KbBlobEdge,
    ProblemPattern,
    SyncCursor,
)
from bwd.kernel.skills import DEFAULT_SKILL

_LEGACY_AUTO = re.compile(r"PAT-[0-9a-f]{32}")


def _remove_generated(
    db: Session,
    keys: list[str],
    initial: set[str],
    cards: list[AttributionCard],
    *,
    demo_only: bool,
) -> set[str]:
    """Remove fixture-owned analysis results, retaining every independently referenced anchor."""
    linked = {c.pattern_id for c in cards if c.pattern_id}
    origins = {pattern_origin(key) for key in keys}
    signatures = {(c.primary_category, c.error_fingerprint, c.attribution_type) for c in cards}
    pointers: dict[str, str | None] = {}
    candidates = set()
    for p in db.scalars(select(ProblemPattern)):
        key = p.pattern_id
        pointers[key] = p.merged_into_pattern_id
        if key in initial or p.skill_id != DEFAULT_SKILL:
            continue
        signature = (p.primary_category, p.representative_fingerprint, p.attribution_type)
        legacy = _LEGACY_AUTO.fullmatch(key) and (
            key in linked or (demo_only and signature in signatures)
        )
        if key.rpartition("-")[0] in origins or legacy:
            candidates.add(key)
    if not candidates:
        return set()
    keep = set(
        db.scalars(
            select(AttributionCard.pattern_id).where(
                AttributionCard.pattern_id.in_(candidates),
                AttributionCard.healing_task_id.not_in(keys),
            )
        )
    )
    keep.update(
        db.scalars(
            select(ImprovementProposal.pattern_id).where(
                ImprovementProposal.pattern_id.in_(candidates)
            )
        )
    )
    keep.update(
        db.scalars(
            select(ProblemPattern.pattern_id).where(
                ProblemPattern.pattern_id.in_(candidates),
                ProblemPattern.linked_release_id.is_not(None),
            )
        )
    )
    anchors = ["pat:" + key for key in candidates]
    for src, dst in db.execute(
        select(KbBlobEdge.src_ref, KbBlobEdge.dst_ref).where(
            or_(KbBlobEdge.src_ref.in_(anchors), KbBlobEdge.dst_ref.in_(anchors))
        )
    ):
        keep.update(ref.removeprefix("pat:") for ref in (src, dst) if ref.startswith("pat:"))
    # A surviving alias must retain its complete target chain.
    retained = (pointers.keys() - candidates) | (pointers.keys() & keep)
    pending = list(retained)
    while pending:
        target = pointers[pending.pop()]
        if target and target not in retained:
            retained.add(target)
            pending.append(target)
    removable = candidates - retained
    if removable:
        db.execute(
            update(ProblemPattern)
            .where(ProblemPattern.pattern_id.in_(removable))
            .values(merged_into_pattern_id=None)
        )
        db.execute(delete(ProblemPattern).where(ProblemPattern.pattern_id.in_(removable)))
    return candidates & retained


def seed_workbench(
    db: Session,
    board: Workbench,
    keys: list[str],
    pattern_ids: set[str],
    *,
    reset: bool,
) -> None:
    keys = list(
        db.scalars(
            select(HealingTask.healing_task_id).where(
                HealingTask.healing_task_id.in_(keys), HealingTask.skill_id == DEFAULT_SKILL
            )
        )
    )
    query = (
        select(AttributionCard, HealingTask.task_started_at)
        .join(HealingTask)
        .where(HealingTask.healing_task_id.in_(keys))
        .order_by(HealingTask.healing_task_id)
    )
    cards = [card for card, _ in db.execute(query)]
    preserved: set[str] = set()
    if reset:
        external_tasks = select(HealingTask.healing_task_id).where(
            HealingTask.skill_id == DEFAULT_SKILL, HealingTask.healing_task_id.not_in(keys)
        )
        demo_only = not db.scalar(select(external_tasks.exists()))
        preserved = _remove_generated(db, keys, pattern_ids, cards, demo_only=demo_only)
        if demo_only:
            # Restore the horizon when every task for the default Skill is a fixture.
            db.execute(delete(SyncCursor).where(SyncCursor.job_name == ANALYSIS_WEEK_JOB))
    existing = set()
    for card in cards:
        existing.add(card.healing_task_id)
        if reset:
            card.pattern_id = None
            card.sampled_for_audit_week = None
            card.human_audit_accurate = card.human_audit_note = None
            card.evidence_refs = []
    db.flush()
    # A regular replay preserves existing grades for unchanged evidence. A corrected
    # source gets a fresh conclusion in the same card and retains its place in the queue.
    board.replay_tasks(db, keys, catalog_ids=pattern_ids)
    queues: dict[str, list[AttributionCard]] = defaultdict(list)
    latest: datetime | None = None
    for card, stamp in db.execute(query):
        latest = max(latest, stamp) if latest else stamp
        if card.sampled_for_audit_week and (reset or card.healing_task_id not in existing):
            queues[card.sampled_for_audit_week].append(card)
    for cards in queues.values():
        for i, card in enumerate(cards[:3]):
            card.human_audit_accurate = i != 2
            card.human_audit_note = "演示样本已核对报告。" if i != 2 else "演示样本的归因依据不足。"
    db.flush()
    if latest:
        board.refresh_frequencies(
            db, latest.astimezone(UTC).strftime("%G-W%V"), pattern_ids | preserved
        )
