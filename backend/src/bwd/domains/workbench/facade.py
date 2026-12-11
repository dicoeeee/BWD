"""Weekly S3–S6 analysis, reviewer actions and receipt callbacks owned by Workbench."""

from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.db import create_db_engine, session_factory
from bwd.kernel.enums import ProposalStatus
from bwd.kernel.errors import ForbiddenError
from bwd.kernel.models import AttributionCard, HealingTask, ProblemPattern, SyncCursor
from bwd.kernel.settings import Settings
from bwd.kernel.skills import DEFAULT_SKILL
from bwd.ports.agent_runtime import AgentRuntimePort
from bwd.ports.storage import ObjectStoragePort

from ._internal import attribution, facts, lifecycle, patterns, weekly
from ._internal.facts import WORKBENCH_LOCK
from ._internal.patterns import pattern_origin
from ._internal.proposal_types import (
    Candidate,
    ConfigFile,
    ManualProposal,
    PipelineRun,
    ProposalView,
    Review,
    Verify,
)
from ._internal.proposals import Proposals
from ._internal.registry import SkillRegistry
from ._internal.s8_runner import S8Runner
from ._internal.views import (
    AuditSample,
    Grade,
    Merge,
    Overview,
    Patch,
    PatternView,
    WeekKey,
    monday,
    require_default_skill,
    week_of,
)

__all__ = [
    "SkillRegistry",
    "require_default_skill",
    "Proposals",
    "S8Runner",
    "Candidate",
    "ConfigFile",
    "ManualProposal",
    "PipelineRun",
    "ProposalView",
    "Review",
    "Verify",
    "ANALYSIS_WEEK_JOB",
    "WORKBENCH_LOCK",
    "AuditSample",
    "Grade",
    "Merge",
    "Overview",
    "Patch",
    "PatternView",
    "WeekKey",
    "Workbench",
    "mark_released",
    "pattern_titles",
    "pattern_origin",
    "revert_released",
]

ANALYSIS_WEEK_JOB = "workbench.analysis_week"


def _reviewer(who: TrustedCallerIdentity) -> None:
    if not who.is_bwd_reviewer:
        raise ForbiddenError("Reviewer required")


class Workbench:
    def __init__(
        self,
        engine: Engine,
        agent: AgentRuntimePort,
        storage: ObjectStoragePort,
        *,
        observation_weeks: int = 2,
        drop_ratio: float = 0.5,
        rebound_ratio: float = 0.8,
    ):
        self._write = session_factory(engine)
        self._read = session_factory(engine.execution_options(isolation_level="REPEATABLE READ"))
        self._agent = agent
        self._storage = storage
        self._observation = observation_weeks, drop_ratio, rebound_ratio

    def run_week(self, week_key: str) -> None:
        start = monday(week_key)
        if week_of(start) != week_key:
            raise ValueError("Expected UTC ISO week YYYY-Www")
        end = start + patterns.WEEK
        with self._write.begin() as db:
            facts.write_lock(db)
            ids = facts.task_ids(end - patterns.WINDOW, end)
            # Collector and finding reviewers lock these same source tasks before changing facts.
            db.execute(ids.order_by(HealingTask.healing_task_id).with_for_update()).all()
            rows = facts.load(db, ids)
            attribution.attribute(db, rows, self._agent, self._storage)
            library = patterns.library(db)
            patterns.assign(db, rows, library, self._agent)
            weekly.sample(db, [f for f in rows if f.task.task_started_at >= start], week_key)
            cursor = db.get(SyncCursor, ANALYSIS_WEEK_JOB)
            if cursor and cursor.cursor and cursor.cursor > week_key:
                latest_end = monday(cursor.cursor) + patterns.WEEK
                # Apply the earlier window's status transitions before publishing latest counts.
                patterns.refresh(library, rows, end, advance_status=True)
                # A newly discovered family can now explain already analyzed later weeks.
                # Match only existing cards: S4 and the discovery threshold stay in their window.
                later_ids = facts.task_ids(end, latest_end).where(
                    HealingTask.healing_task_id.in_(
                        select(AttributionCard.healing_task_id).where(
                            AttributionCard.pattern_id.is_(None)
                        )
                    )
                )
                db.execute(later_ids.order_by(HealingTask.healing_task_id).with_for_update()).all()
                patterns.assign(db, facts.load(db, later_ids), library, self._agent, discover=False)
                end = latest_end
                rows = facts.load(db, facts.task_ids(end - patterns.WINDOW, end))
            elif cursor is None:
                db.add(SyncCursor(job_name=ANALYSIS_WEEK_JOB, cursor=week_key))
            else:
                cursor.cursor = week_key
            patterns.refresh(library, rows, end, advance_status=True)
            lifecycle.proposal_outcomes(db, library)
            lifecycle.observe(db, library, end, *self._observation)

    def replay_tasks(
        self, db: Session, task_ids: list[str], *, catalog_ids: set[str] | None = None
    ) -> None:
        """Attribute recorded tasks, match the existing catalog, and fill their audit weeks."""
        facts.write_lock(db)
        ids = select(HealingTask.healing_task_id).where(HealingTask.healing_task_id.in_(task_ids))
        rows = facts.load(db, ids)
        previous = {f.key: (f.card.evidence_refs, f.card.pattern_id) for f in rows if f.card}
        attribution.attribute(db, rows, self._agent, self._storage)
        # Ordinary seed replays preserve assignment decisions for unchanged recordings.
        revised = [
            f
            for f in rows
            if f.card
            and (
                previous.get(f.key) != (f.card.evidence_refs, f.card.pattern_id)
                or (f.card.pattern_id and not patterns.eligible(f))
            )
        ]
        patterns.assign(
            db, revised, patterns.library(db), self._agent, discover=False, catalog_ids=catalog_ids
        )
        by_week: dict[str, list[facts.Facts]] = defaultdict(list)
        for row in rows:
            by_week[week_of(row.task.task_started_at)].append(row)
        for week, cohort in by_week.items():
            weekly.sample(db, cohort, week)
        db.flush()

    @staticmethod
    def refresh_frequencies(db: Session, week: str, pattern_ids: set[str]) -> None:
        """Recount imported memberships using the same weights and terminal owners as S6."""
        facts.write_lock(db)
        cursor = db.get(SyncCursor, ANALYSIS_WEEK_JOB)
        latest = max(week, cursor.cursor) if cursor and cursor.cursor else week
        end = monday(latest) + patterns.WEEK
        library = patterns.library(db)
        rows = facts.load(db, facts.task_ids(end - patterns.WINDOW, end))
        patterns.refresh(library, rows, end, ids=pattern_ids)

    def overview(
        self,
        who: TrustedCallerIdentity,
        week_key: str | None = None,
        primary_category: str | None = None,
        release_id: str | None = None,
    ) -> Overview:
        with self._read() as db:
            return weekly.overview(db, who, week_key, primary_category, release_id)

    def audit_sample(self, who: TrustedCallerIdentity, week_key: str | None = None) -> AuditSample:
        with self._read() as db:
            return weekly.audit(db, who, week_key)

    def grade(self, who: TrustedCallerIdentity, card_id: str, body: Grade) -> AuditSample:
        _reviewer(who)
        with self._write.begin() as db:
            facts.write_lock(db)
            return weekly.grade(db, who, card_id, body)

    def list_patterns(self) -> list[PatternView]:
        with self._read() as db:
            return [
                PatternView.model_validate(p)
                for p in db.scalars(
                    select(ProblemPattern)
                    .where(ProblemPattern.skill_id == DEFAULT_SKILL)
                    .order_by(ProblemPattern.priority_score.desc(), ProblemPattern.pattern_id)
                )
            ]

    def patch(self, who: TrustedCallerIdentity, pattern_id: str, body: Patch) -> PatternView:
        _reviewer(who)
        with self._write.begin() as db:
            facts.write_lock(db)
            return PatternView.model_validate(lifecycle.patch(db, pattern_id, body))

    def merge(self, who: TrustedCallerIdentity, body: Merge) -> PatternView:
        _reviewer(who)
        with self._write.begin() as db:
            facts.write_lock(db)
            library = patterns.library(db)
            target = lifecycle.merge(library, body.source_pattern_id, body.target_pattern_id)
            cursor = db.get(SyncCursor, ANALYSIS_WEEK_JOB)
            stamp = db.scalar(
                select(func.max(HealingTask.task_started_at))
                .join(AttributionCard)
                .where(HealingTask.skill_id == DEFAULT_SKILL)
            )
            key = cursor.cursor if cursor and cursor.cursor else week_of(stamp) if stamp else None
            if key:
                end = monday(key) + patterns.WEEK
                patterns.refresh(
                    library, facts.load(db, facts.task_ids(end - patterns.WINDOW, end)), end
                )
            return PatternView.model_validate(target)


@contextmanager
def _receipt_transaction(engine: Engine | None) -> Iterator[Session]:
    owned = engine is None
    engine = engine or create_db_engine(Settings())
    try:
        with Session(engine) as db, db.begin():
            facts.write_lock(db)
            yield db
    finally:
        if owned:
            engine.dispose()


def mark_released(
    release_id: str,
    proposal_ids: list[str],
    activated_at: datetime,
    *,
    engine: Engine | None = None,
) -> None:
    with _receipt_transaction(engine) as db:
        lifecycle.mark(db, release_id, proposal_ids, activated_at)


def revert_released(
    release_id: str,
    proposal_ids: list[str],
    revert_proposal_status: str,
    *,
    engine: Engine | None = None,
) -> None:
    with _receipt_transaction(engine) as db:
        lifecycle.revert(db, release_id, proposal_ids, ProposalStatus(revert_proposal_status))


def pattern_titles(engine: Engine, ids: list[str]) -> dict[str, str]:
    if not ids:
        return {}
    with Session(engine) as db:
        return {
            key: title
            for key, title in db.execute(
                select(ProblemPattern.pattern_id, ProblemPattern.title).where(
                    ProblemPattern.skill_id == DEFAULT_SKILL, ProblemPattern.pattern_id.in_(ids)
                )
            )
        }
