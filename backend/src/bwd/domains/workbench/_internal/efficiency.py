"""Select the weekly clean-pass comparison cohort using recorded production costs."""

from bisect import bisect_left
from collections import defaultdict
from datetime import timedelta
from math import ceil

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from bwd.kernel.enums import SignalTagBase
from bwd.kernel.models import HealingTask

from . import facts
from .facts import Facts
from .views import monday, week_of


def clean_pass(row: Facts) -> bool:
    # Independent delivery, timeout and confirmed safety signals retain their own analysis.
    return not row.confirmed and set(row.task.signal_tags) == {
        SignalTagBase.SINGLE_ROUND_CLEAN_PASS
    }


def costs(row: Facts) -> tuple[int | None, int | None]:
    seconds = [r.duration_sec for r in row.rounds if r.duration_sec is not None]
    duration = sum(seconds) if seconds else None
    if duration is None and row.task.task_finished_at is not None:
        duration = int((row.task.task_finished_at - row.task.task_started_at).total_seconds())
    usage = [r.token_usage for r in row.rounds if r.token_usage is not None]
    tokens = (
        sum(
            u.get(key, 0)
            for u in usage
            for key in ("input_tokens", "output_tokens", "cache_read_tokens")
        )
        if usage
        else None
    )
    return duration, tokens


def _top(cohort: list[Facts]) -> set[str]:
    measurements = {row.key: costs(row) for row in cohort}
    durations = sorted(d for d, _ in measurements.values() if d is not None)
    tokens = sorted(t for _, t in measurements.values() if t is not None)

    def percentile(value: int | None, observed: list[int]) -> float:
        return (
            bisect_left(observed, value) / len(observed) if value is not None and value > 0 else 0.0
        )

    # A single budget across both metrics. Tied observations share a percentile,
    # so a flat or entirely missing series cannot manufacture an efficiency incident.
    ranked = []
    for key, (duration, count) in measurements.items():
        ranks = sorted((percentile(duration, durations), percentile(count, tokens)), reverse=True)
        if ranks[0] > 0:
            ranked.append((-ranks[0], -ranks[1], key))
    return {key for _, _, key in sorted(ranked)[: ceil(len(cohort) / 10)]}


def outliers(db: Session, candidates: list[Facts]) -> set[str]:
    weeks = {monday(week_of(f.task.task_started_at)) for f in candidates if clean_pass(f)}
    if not weeks:
        return set()
    # The same full UTC week sets the cutoff for analysis, partial imports, and template checks.
    ids = select(HealingTask.healing_task_id).where(
        HealingTask.skill_id == candidates[0].task.skill_id,
        HealingTask.signal_tags.contains([SignalTagBase.SINGLE_ROUND_CLEAN_PASS]),
        or_(
            *(
                and_(
                    HealingTask.task_started_at >= w,
                    HealingTask.task_started_at < w + timedelta(weeks=1),
                )
                for w in weeks
            )
        ),
    )
    cohorts: dict[str, list[Facts]] = defaultdict(list)
    for f in facts.load(db, ids):
        if clean_pass(f) and not f.excluded:
            cohorts[week_of(f.task.task_started_at)].append(f)
    return {key for cohort in cohorts.values() for key in _top(cohort)}
