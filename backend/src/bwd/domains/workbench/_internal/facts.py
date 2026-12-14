"""Read one row per production task, with its ordered round and failure-object evidence."""

import logging
from dataclasses import dataclass, field
from datetime import datetime
from time import perf_counter
from typing import Literal

from sqlalchemy import Select, event, func, select
from sqlalchemy.orm import Session, SessionTransaction

from bwd.domains.collector.facade import (
    classification_categories,
    classification_name,
    visible_task_ids,
)
from bwd.domains.evaluation.facade import confirmed_production_findings
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.models import (
    AttributionCard,
    HealingRound,
    HealingTask,
    MrBackfillEvent,
    RoundClassification,
)
from bwd.kernel.settings import Settings
from bwd.kernel.skills import DEFAULT_SKILL

WORKBENCH_LOCK = "bwd:workbench"
UNKNOWN = "分类待定"
ForceMajeure = Literal["infra", "permission", "flaky"]
# Exact classified causes, never a substring search of unconfirmed report prose.
_EXCLUSIONS: dict[str, ForceMajeure] = {
    "infra": "infra",
    "infra_error": "infra",
    "infrastructure": "infra",
    "基础设施故障": "infra",
    "runner_down": "infra",
    "network_outage": "infra",
    "image_unavailable": "infra",
    "permission": "permission",
    "permission_denied": "permission",
    "权限缺失": "permission",
    "permission/missing": "permission",
    "flaky/confirmed": "flaky",
    "confirmed_flaky": "flaky",
    "已确认flaky": "flaky",
}


@dataclass
class Facts:
    task: HealingTask
    card: AttributionCard | None
    mr: MrBackfillEvent | None
    rounds: list[HealingRound] = field(default_factory=list)
    classifications: list[RoundClassification] = field(default_factory=list)
    confirmed: bool = False

    @property
    def key(self) -> str:
        return self.task.healing_task_id

    @property
    def category(self) -> str:
        # Classifications arrive in latest round, then lowest failure-object index order.
        return next(
            (
                row.primary_category.strip()
                for row in self.classifications
                if row.primary_category.strip() not in ("", UNKNOWN)
            ),
            UNKNOWN,
        )

    @property
    def categories(self) -> list[str]:
        return classification_categories(self.classifications)

    @property
    def excluded(self) -> ForceMajeure | None:
        if self.rounds and all(r.scheduler_exit_reason == "infra_error" for r in self.rounds):
            return "infra"
        causes = []
        for row in self.classifications:
            if row.round_no != self.classifications[0].round_no:
                break
            label = classification_name(row.primary_category, row.final_path)
            name = "".join(label.casefold().split())
            reason = _EXCLUSIONS.get(name) or _EXCLUSIONS.get(name.rsplit("/", 1)[-1])
            if reason is None:
                return None
            causes.append(reason)
        # A second repairable failure object keeps the whole task in clustering.
        return causes[0] if causes else None


def _report_lock(db: Session, transaction: SessionTransaction) -> None:
    if transaction.parent is not None:
        return  # Flushes and savepoints do not end the owning transaction.
    timing = db.info.pop(WORKBENCH_LOCK, None)
    if timing is None:
        return
    acquired, wait_ms, threshold = timing
    hold_ms = (perf_counter() - acquired) * 1000
    if max(wait_ms, hold_ms) > threshold:
        logging.getLogger(__name__).warning(
            "Slow WORKBENCH_LOCK",
            extra={
                "lock_name": WORKBENCH_LOCK,
                "wait_ms": round(wait_ms, 3),
                "hold_ms": round(hold_ms, 3),
                "threshold_ms": threshold,
            },
        )


def write_lock(db: Session, settings: Settings | None = None) -> None:
    # Weeks overlap and merges change the global alias graph. Serialize these writers across
    # processes before reading membership, audit slots, or the current release binding.
    threshold = (settings or Settings()).workbench_lock_warn_ms
    if not event.contains(db, "after_transaction_end", _report_lock):
        event.listen(db, "after_transaction_end", _report_lock)
    start = perf_counter()
    db.execute(select(func.pg_advisory_xact_lock(func.hashtext(WORKBENCH_LOCK))))
    acquired = perf_counter()
    db.info.setdefault(WORKBENCH_LOCK, (acquired, (acquired - start) * 1000, threshold))


def scoped_tasks(
    caller: TrustedCallerIdentity | None = None, skill_id: str = DEFAULT_SKILL
) -> Select[str]:
    stmt = select(HealingTask.healing_task_id) if caller is None else visible_task_ids(caller)
    return stmt.where(HealingTask.skill_id == skill_id)


def task_ids(
    start: datetime,
    end: datetime,
    caller: TrustedCallerIdentity | None = None,
    skill_id: str = DEFAULT_SKILL,
) -> Select[str]:
    return scoped_tasks(caller, skill_id).where(
        HealingTask.task_started_at >= start, HealingTask.task_started_at < end
    )


def load(db: Session, ids: Select[str]) -> list[Facts]:
    facts = {
        task.healing_task_id: Facts(task, card, mr)
        for task, card, mr in db.execute(
            select(HealingTask, AttributionCard, MrBackfillEvent)
            .outerjoin(
                AttributionCard, AttributionCard.healing_task_id == HealingTask.healing_task_id
            )
            .outerjoin(
                MrBackfillEvent, MrBackfillEvent.healing_task_id == HealingTask.healing_task_id
            )
            .where(HealingTask.healing_task_id.in_(ids))
            .order_by(HealingTask.task_started_at, HealingTask.healing_task_id)
        )
    }
    if not facts:
        return []
    # Bind a common membership so each projection describes the same task set.
    keys = list(facts)
    for row in db.scalars(
        select(HealingRound)
        .where(HealingRound.healing_task_id.in_(keys))
        .order_by(HealingRound.round_no)
    ):
        facts[row.healing_task_id].rounds.append(row)
    for obj in db.scalars(
        select(RoundClassification)
        .where(RoundClassification.healing_task_id.in_(keys))
        .order_by(RoundClassification.round_no.desc(), RoundClassification.failure_object_idx)
    ):
        facts[obj.healing_task_id].classifications.append(obj)
    for key in confirmed_production_findings(db, keys):
        facts[key].confirmed = True
    return list(facts.values())


def available_weeks(db: Session, caller: TrustedCallerIdentity, skill_id: str) -> list[str]:
    week = func.to_char(func.timezone("UTC", HealingTask.task_started_at), 'IYYY-"W"IW')
    return list(
        db.scalars(
            select(week)
            .distinct()
            .where(HealingTask.healing_task_id.in_(scoped_tasks(caller, skill_id)))
            .order_by(week.desc())
        )
    )
