"""Stable stratified audit sampling and scoped weekly projections."""

import hashlib
from collections import Counter, defaultdict, deque
from collections.abc import Sequence
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bwd.domains.collector.facade import AttributionView, lock_visible_task
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import AttributionCard, HealingTask, Skill
from bwd.kernel.settings import Settings
from bwd.kernel.skills import DEFAULT_SKILL

from . import facts, patterns
from .attribution import references
from .facts import Facts
from .skill_scope import authorized, visible_catalog
from .views import (
    Accuracy,
    AuditCard,
    AuditSample,
    Grade,
    Overview,
    Ratio,
    ReleaseSummary,
    SignalCount,
    WeeklyKpis,
    monday,
)


def _priority(f: Facts, c: AttributionCard) -> int:
    risk = (
        patterns.safety(f)
        or "FAKE_FIX_RULE_TRIGGERED" in f.task.signal_tags
        or c.disposition_verdict == "compliance_violation"
        or bool(
            {"security", "policy", "manifest", "compliance"}.intersection(
                f.category.casefold().split("/")
            )
        )
        or c.improvement_target.get("layer") in ("enterprise_policy", "enterprise_output")
    )
    return 0 if risk else 1 if c.confidence == "low" else 2


def _order(week: str, f: Facts) -> str:
    return hashlib.sha256(f"{week}:{f.key}".encode()).hexdigest()


def _global_sample(db: Session, week: str, cap: int) -> None:
    # Skills finish in separate transactions. Recompute ungraded slots under WORKBENCH_LOCK
    # so a later Skill gets its turn regardless of worker order. Never move reviewed cards.
    start = monday(week)
    ids = (
        select(HealingTask.healing_task_id)
        .join(Skill)
        .join(AttributionCard, AttributionCard.healing_task_id == HealingTask.healing_task_id)
        .where(
            Skill.status == "active",
            HealingTask.task_started_at >= start,
            HealingTask.task_started_at < start + patterns.WEEK,
            AttributionCard.human_audit_accurate.is_(None),
        )
    )
    # Archived and graded samples still consume their existing weekly slots.
    pinned = Counter(
        db.scalars(
            select(HealingTask.skill_id)
            .join(AttributionCard)
            .where(AttributionCard.sampled_for_audit_week == week)
        )
    )
    pools: dict[str, list[tuple[int, str, AttributionCard]]] = defaultdict(list)
    for f in facts.load(db, ids):
        c = f.card
        if c is None or c.sampled_for_audit_week not in (None, week):
            continue
        if c.sampled_for_audit_week == week:
            pinned[f.task.skill_id] -= 1
            c.sampled_for_audit_week = None
        if not f.excluded:
            pools[f.task.skill_id].append((_priority(f, c), _order(week, f), c))
    slots = max(cap - sum(pinned.values()), 0)
    ranked = [
        (turn, priority, skill, card)
        for skill, pool in pools.items()
        for turn, (priority, _, card) in enumerate(sorted(pool), start=pinned[skill])
    ]
    for _, _, _, card in sorted(ranked)[:slots]:
        card.sampled_for_audit_week = week


def sample(db: Session, rows: list[Facts], week: str, settings: Settings) -> None:
    cap = settings.weekly_audit_cap
    if settings.weekly_audit_cap_mode == "global":
        _global_sample(db, week, cap)
        return
    if not rows:
        return
    skill_id = rows[0].task.skill_id
    status = select(Skill.status).where(Skill.skill_id == skill_id).with_for_update(read=True)
    if db.scalar(status) != "active":
        return
    sampled = select(AttributionCard.healing_task_id).where(
        AttributionCard.sampled_for_audit_week == week,
        AttributionCard.healing_task_id.in_(facts.scoped_tasks(skill_id=skill_id)),
    )
    used = db.scalar(select(func.count()).select_from(sampled.subquery())) or 0
    if used > cap:
        # A replay may contain only one task. Trim the whole existing Skill/week queue
        # without admitting late arrivals or displacing any human decision.
        removable = sorted(
            (_priority(f, c), _order(week, f), c)
            for f in facts.load(db, sampled)
            if (c := f.card) is not None and c.human_audit_accurate is None
        )
        for _, _, card in removable[-(used - cap) :]:
            card.sampled_for_audit_week = None
        return
    if used == cap:
        return
    # Rotate between high-risk, low-confidence and ordinary cards within this Skill.
    strata: dict[int, dict[str, list[Facts]]] = defaultdict(lambda: defaultdict(list))
    for f in rows:
        c = f.card
        if f.excluded or c is None or c.sampled_for_audit_week is not None:
            continue
        strata[_priority(f, c)][f.category].append(f)
    buckets = []
    for categories in (strata[i] for i in sorted(strata)):
        groups = deque(
            deque(sorted(items, key=lambda f: _order(week, f)))
            for _, items in sorted(categories.items())
        )
        buckets.append(groups)
    while used < cap and any(buckets):
        for groups in buckets:
            if groups and used < cap:
                group = groups.popleft()
                c = group.popleft().card
                if c is not None:
                    c.sampled_for_audit_week = week
                    used += 1
                if group:
                    groups.append(group)


def accuracy(rows: Sequence[Facts], week: str | None) -> Accuracy:
    grades = [
        f.card.human_audit_accurate
        for f in rows
        if f.card
        and f.card.sampled_for_audit_week == week
        and f.card.human_audit_accurate is not None
    ]
    return Accuracy.counts(sum(grades), len(grades))


def _sample_rows(
    db: Session, caller: TrustedCallerIdentity, week: str | None, skill_id: str
) -> list[Facts]:
    if week is None:
        return []
    ids = select(AttributionCard.healing_task_id).where(
        AttributionCard.healing_task_id.in_(facts.scoped_tasks(caller, skill_id)),
        AttributionCard.sampled_for_audit_week == week,
    )
    return facts.load(db, ids)


def _analysis_digest(card: AttributionCard) -> str | None:
    for ref in card.evidence_refs:
        if ref.get("kind") == "task" and ref.get("healing_task_id") == card.healing_task_id:
            digest = ref.get("analysis_digest")
            if isinstance(digest, str):
                return digest
    return None


def audit(
    db: Session, caller: TrustedCallerIdentity, week: str | None, skill_id: str, settings: Settings
) -> AuditSample:
    sampled = AttributionCard.sampled_for_audit_week
    weeks = list(db.scalars(
        select(sampled).distinct().where(
            AttributionCard.healing_task_id.in_(facts.scoped_tasks(caller, skill_id)),
            sampled.is_not(None),
        ).order_by(sampled.desc())
    ))
    if week is None and weeks:
        week = weeks[0]
    rows = _sample_rows(db, caller, week, skill_id)
    items = []
    for f in rows:
        if f.card is None:
            continue
        card = AttributionView.model_validate(f.card).model_dump()
        card["evidence_refs"] = references(f)
        card["all_categories"] = f.categories
        card.update(
            analysis_digest=_analysis_digest(f.card),
            entry_scenario=f.task.entry_scenario,
            skill_runtime_context=f.task.skill_runtime_context,
            case_source_type=f.task.case_source_type,
            bwd_snapshot_id=f.task.bwd_snapshot_id,
            diff_extract_status=f.task.diff_extract_status,
            post_adoption_label=f.task.post_adoption_label,
            product_id=f.task.product_id,
            project_id=f.task.project_id,
            skill_version=f.task.skill_version,
            release_id=f.task.release_id,
            outer_final_status=f.task.outer_final_status,
            rounds=len(f.rounds),
            signal_tags=f.task.signal_tags,
        )
        items.append(AuditCard.model_validate(card))
    return AuditSample(
        week_key=week, items=items, accuracy=accuracy(rows, week),
        available_weeks=[w for w in weeks if w is not None],
        weekly_audit_cap=settings.weekly_audit_cap,
        weekly_audit_cap_mode=settings.weekly_audit_cap_mode,
    )


def grade(
    db: Session, caller: TrustedCallerIdentity, key: str, decision: Grade, settings: Settings
) -> AuditSample:
    query = (
        select(AttributionCard, HealingTask.skill_id)
        .join(HealingTask)
        .where(
            AttributionCard.card_id == key,
            AttributionCard.sampled_for_audit_week.is_not(None),
            HealingTask.product_id.in_(caller.allowed_products),
            HealingTask.project_id.in_(caller.allowed_projects),
        )
    )
    if "skill_id" in decision.model_fields_set:
        query = query.where(HealingTask.skill_id == decision.skill_id)
    selected = db.execute(query.with_for_update()).one_or_none()
    if selected is None:
        raise NotFoundError("Unknown sampled card")
    card, skill_id = selected
    authorized(db, skill_id, caller)
    if not lock_visible_task(db, caller, card.healing_task_id):
        raise NotFoundError("Unknown sampled card")
    if (
        "expected_analysis_digest" in decision.model_fields_set
        and decision.expected_analysis_digest != _analysis_digest(card)
    ):
        raise ConflictError("Attribution changed. Refresh the audit sample before grading.")
    card.human_audit_accurate = decision.human_audit_accurate
    card.human_audit_note = decision.human_audit_note
    db.flush()
    return audit(db, caller, card.sampled_for_audit_week, skill_id, settings)


def kpis(rows: Sequence[Facts]) -> WeeklyKpis:
    count = len(rows)
    multi = [f for f in rows if len(f.rounds) > 1]
    first_fail = sum(
        any(r.round_no == 1 and r.outer_verify_status == "failed" for r in f.rounds) for f in rows
    )
    return WeeklyKpis(
        single_round_clean_pass=Ratio.counts(
            sum(
                len(f.rounds) == 1 and "SINGLE_ROUND_CLEAN_PASS" in f.task.signal_tags for f in rows
            ),
            count,
        ),
        round1_outer_fail=Ratio.counts(first_fail, count),
        round1_local_pass_outer_fail=Ratio.counts(
            sum("LOCAL_PASS_OUTER_FAIL@round1" in f.task.signal_tags for f in rows), count
        ),
        multi_round_outer_success=Ratio.counts(
            sum(f.task.outer_final_status == "success" for f in multi), len(multi)
        ),
        outer_success=Ratio.counts(
            sum(f.task.outer_final_status == "success" for f in rows), count
        ),
        excluded=Ratio.counts(sum(f.excluded is not None for f in rows), count),
    )


def _filtered(rows: Sequence[Facts], category: str | None, release: str | None) -> list[Facts]:
    return [
        f
        for f in rows
        if (category is None or f.category == category)
        and (release is None or f.task.release_id == release)
    ]


def overview(
    db: Session,
    caller: TrustedCallerIdentity,
    week: str | None,
    category: str | None,
    release: str | None,
    skill_id: str = DEFAULT_SKILL,
) -> Overview:
    weeks = facts.available_weeks(db, caller, skill_id)
    week = week or next(iter(weeks), None)
    top = []
    releases: dict[str | None, list[Facts]] = defaultdict(list)
    current: list[Facts] = []
    if week and week in weeks:
        start = monday(week)
        end = start + timedelta(weeks=1)
        history = facts.load(db, facts.task_ids(end - patterns.WINDOW, end, caller, skill_id))
        for f in history:
            if f.task.task_started_at >= start:
                releases[f.task.release_id].append(f)
        filtered = _filtered(history, category, release)
        current = [f for f in filtered if f.task.task_started_at >= start]
        catalog = visible_catalog(db, skill_id, caller)
        top = patterns.top(catalog, filtered, end)
    counts = Counter((f.category, tag) for f in current for tag in set(f.task.signal_tags))
    excluded: Counter[str] = Counter(f.excluded for f in current if f.excluded is not None)
    return Overview(
        week_key=week,
        available_weeks=weeks,
        task_count=len(current),
        kpis=kpis(current),
        excluded_counts={reason: excluded[reason] for reason in ("infra", "permission", "flaky")},
        signal_distribution=[
            SignalCount(primary_category=c, signal_tag=t, count=n)
            for (c, t), n in sorted(counts.items())
        ],
        top_patterns=top,
        release_comparison=[
            ReleaseSummary(release_id=r, task_count=len(members), kpis=kpis(members))
            for r, members in sorted(releases.items(), key=lambda kv: kv[0] or "")
        ],
        attribution_accuracy=accuracy(
            _filtered(_sample_rows(db, caller, week, skill_id), category, release), week
        ),
    )
