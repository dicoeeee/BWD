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
from bwd.kernel.models.skills import Skill
from bwd.kernel.settings import Settings
from bwd.kernel.skills import DEFAULT_SKILL
from bwd.ports.agent_runtime import AgentRuntimePort
from bwd.ports.storage import ObjectStoragePort

from ._internal import attribution, facts, lifecycle, patterns, weekly
from ._internal.discussion_material import Materials
from ._internal.discussion_runner import DiscussionRunner
from ._internal.discussion_types import Ask, Decide, DiscussionView, TurnView
from ._internal.discussions import Discussions
from ._internal.evidence_types import (
    EvidenceDecision,
    EvidenceHistory,
    EvidencePage,
    ImprovementList,
    TaskEvidence,
)
from ._internal.facts import WORKBENCH_LOCK
from ._internal.improvements import Improvements
from ._internal.lifecycle import release_proposals
from ._internal.patterns import pattern_origin
from ._internal.proposal_scope import view as proposal_view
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
from ._internal.revision_types import AppliedRevision, DraftExpectation, DraftPreview
from ._internal.rework_types import (
    ReceiptRequest,
    RepairProposal,
    ReturnRecord,
    ReturnRequest,
)
from ._internal.s8_runner import S8Runner
from ._internal.skill_scope import authorized, pattern_summaries, visible_catalog, visible_pattern
from ._internal.views import (
    AuditSample,
    Grade,
    Merge,
    Overview,
    Patch,
    PatternView,
    WeekKey,
    WorkbenchWrite,
    monday,
    week_of,
)

__all__ = [
    "authorized", "ReceiptRequest", "RepairProposal", "ReturnRecord", "ReturnRequest",
    "Ask","Decide","DiscussionView","TurnView","Discussions","DiscussionRunner","Materials",
    "AppliedRevision","DraftExpectation","DraftPreview",
    "EvidenceDecision", "EvidenceHistory", "EvidencePage", "ImprovementList", "TaskEvidence",
    "WorkbenchWrite", "SkillRegistry", "Proposals", "S8Runner", "Candidate",
    "ConfigFile", "ManualProposal", "PipelineRun", "ProposalView", "Review", "Verify",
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
    "release_proposals",
    "proposal_view",
    "pattern_titles",
    "pattern_summaries",
    "pattern_origin",
    "revert_released",
]

ANALYSIS_WEEK_JOB = "workbench.analysis_week"


def _cursor_key(skill_id: str) -> str:
    return ANALYSIS_WEEK_JOB if skill_id == DEFAULT_SKILL else f"{ANALYSIS_WEEK_JOB}:{skill_id}"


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
        settings: Settings | None = None,
        observation_weeks: int = 2,
        drop_ratio: float = 0.5,
        rebound_ratio: float = 0.8,
    ):
        self._settings = settings or Settings()
        self.improvements = Improvements(engine, self._settings)
        self._write = session_factory(engine)
        self._read = session_factory(engine.execution_options(isolation_level="REPEATABLE READ"))
        self._agent = agent
        self._storage = storage
        self._observation = observation_weeks, drop_ratio, rebound_ratio

    def active_skills(self) -> list[str]:
        with self._read() as db:
            return list(
                db.scalars(
                    select(Skill.skill_id).where(Skill.status == "active").order_by(Skill.skill_id)
                )
            )

    def run_week(
        self, week_key: str, skill_id: str = DEFAULT_SKILL, who: TrustedCallerIdentity | None = None
    ) -> None:
        start = monday(week_key)
        if week_of(start) != week_key:
            raise ValueError("Expected UTC ISO week YYYY-Www")
        end = start + patterns.WEEK
        with self._write.begin() as db:
            facts.write_lock(db, self._settings)
            authorized(db, skill_id, who, active=True)
            if who:
                _reviewer(who)
                # Refreshing the shared catalog requires access to its entire task population.
                hidden = facts.scoped_tasks(skill_id=skill_id).where(
                    HealingTask.healing_task_id.not_in(facts.scoped_tasks(who, skill_id))
                )
                if db.scalar(select(hidden.exists())):
                    raise ForbiddenError("Incomplete task grants for weekly reconciliation")
            ids = facts.task_ids(end - patterns.WINDOW, end, skill_id=skill_id)
            db.execute(ids.order_by(HealingTask.healing_task_id).with_for_update()).all()
            rows = facts.load(db, ids)
            attribution.attribute(db, rows, self._agent, self._storage)
            library = patterns.library(db, skill_id)
            patterns.assign(db, rows, library, self._agent)
            cohort = [f for f in rows if f.task.task_started_at >= start]
            weekly.sample(db, cohort, week_key, self._settings)
            job = _cursor_key(skill_id)
            cursor = db.get(SyncCursor, job)
            if cursor and cursor.cursor and cursor.cursor > week_key:
                latest_end = monday(cursor.cursor) + patterns.WEEK
                patterns.refresh(library, rows, end, advance_status=True)
                # Match later existing cards without moving the discovery window.
                later_ids = facts.task_ids(end, latest_end, skill_id=skill_id).where(
                    HealingTask.healing_task_id.in_(
                        select(AttributionCard.healing_task_id).where(
                            AttributionCard.pattern_id.is_(None)
                        )
                    )
                )
                db.execute(later_ids.order_by(HealingTask.healing_task_id).with_for_update()).all()
                patterns.assign(db, facts.load(db, later_ids), library, self._agent, discover=False)
                end = latest_end
                rows = facts.load(db, facts.task_ids(end - patterns.WINDOW, end, skill_id=skill_id))
            elif cursor is None:
                db.add(SyncCursor(job_name=job, cursor=week_key))
            else:
                cursor.cursor = week_key
            patterns.refresh(library, rows, end, advance_status=True)
            lifecycle.proposal_outcomes(db, library)
            lifecycle.observe(db, library, end, *self._observation)

    def replay_tasks(
        self, db: Session, task_ids: list[str], *, catalog_ids: set[str] | None = None
    ) -> None:
        """Attribute recorded tasks, match their own catalogs, and fill their audit weeks."""
        facts.write_lock(db, self._settings)
        cohorts: dict[str, list[facts.Facts]] = defaultdict(list)
        for row in facts.load(
            db, select(HealingTask.healing_task_id).where(HealingTask.healing_task_id.in_(task_ids))
        ):
            cohorts[row.task.skill_id].append(row)
        for skill_id, rows in cohorts.items():
            previous = {f.key: (f.card.evidence_refs, f.card.pattern_id) for f in rows if f.card}
            attribution.attribute(db, rows, self._agent, self._storage)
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
                db,
                revised,
                patterns.library(db, skill_id),
                self._agent,
                discover=False,
                catalog_ids=catalog_ids,
            )
            by_week: dict[str, list[facts.Facts]] = defaultdict(list)
            for row in rows:
                by_week[week_of(row.task.task_started_at)].append(row)
            for week, cohort in by_week.items():
                weekly.sample(db, cohort, week, self._settings)
        db.flush()

    @staticmethod
    def refresh_frequencies(db: Session, week: str, pattern_ids: set[str]) -> None:
        facts.write_lock(db)
        skills = db.scalars(
            select(ProblemPattern.skill_id)
            .where(ProblemPattern.pattern_id.in_(pattern_ids))
            .distinct()
        )
        for skill_id in skills:
            cursor = db.get(SyncCursor, _cursor_key(skill_id))
            latest = max(week, cursor.cursor) if cursor and cursor.cursor else week
            end = monday(latest) + patterns.WEEK
            library = patterns.library(db, skill_id)
            rows = facts.load(db, facts.task_ids(end - patterns.WINDOW, end, skill_id=skill_id))
            patterns.refresh(library, rows, end, ids=pattern_ids & library.keys())

    def overview(
        self,
        who: TrustedCallerIdentity,
        week_key: str | None = None,
        primary_category: str | None = None,
        release_id: str | None = None,
        skill_id: str = DEFAULT_SKILL,
    ) -> Overview:
        with self._read() as db:
            authorized(db, skill_id, who)
            return weekly.overview(db, who, week_key, primary_category, release_id, skill_id)

    def audit_sample(
        self, who: TrustedCallerIdentity, week_key: str | None = None, skill_id: str = DEFAULT_SKILL
    ) -> AuditSample:
        with self._read() as db:
            authorized(db, skill_id, who)
            return weekly.audit(db, who, week_key, skill_id, self._settings)

    def grade(self, who: TrustedCallerIdentity, card_id: str, body: Grade) -> AuditSample:
        _reviewer(who)
        with self._write.begin() as db:
            facts.write_lock(db, self._settings)
            return weekly.grade(db, who, card_id, body, self._settings)

    def list_patterns(
        self, who: TrustedCallerIdentity | None = None, skill_id: str = DEFAULT_SKILL, q: str = ""
    ) -> list[PatternView]:
        with self._read() as db:
            catalog = visible_catalog(db, skill_id, who)
            views = _project(db, skill_id, catalog, who)
            term = q.strip().casefold()
            return [
                p for p in views
                if term in f"{p.title} {p.pattern_id} {p.primary_category}".casefold()
            ]

    def patch(self, who: TrustedCallerIdentity, pattern_id: str, body: Patch) -> PatternView:
        _reviewer(who)
        with self._write.begin() as db:
            facts.write_lock(db, self._settings)
            visible_pattern(
                db, who, pattern_id, body.skill_id if "skill_id" in body.model_fields_set else None
            )
            row = lifecycle.patch(db, pattern_id, body)
            catalog = visible_catalog(db, row.skill_id, who)
            views = _project(db, row.skill_id, catalog, who)
            return next(p for p in views if p.pattern_id == pattern_id)

    def merge(self, who: TrustedCallerIdentity, body: Merge) -> PatternView:
        _reviewer(who)
        with self._write.begin() as db:
            facts.write_lock(db, self._settings)
            requested = body.skill_id if "skill_id" in body.model_fields_set else None
            src = visible_pattern(db, who, body.source_pattern_id, requested)
            visible_pattern(db, who, body.target_pattern_id, src.skill_id)
            library = patterns.library(db, src.skill_id)
            target = lifecycle.merge(library, body.source_pattern_id, body.target_pattern_id)
            end = _analysis_end(db, src.skill_id)
            if end:
                ids = facts.task_ids(end - patterns.WINDOW, end, skill_id=src.skill_id)
                patterns.refresh(library, facts.load(db, ids), end)
            catalog = visible_catalog(db, src.skill_id, who)
            views = _project(db, src.skill_id, catalog, who)
            return next(p for p in views if p.pattern_id == target.pattern_id)


def _analysis_end(db: Session, skill_id: str) -> datetime | None:
    cursor = db.get(SyncCursor, _cursor_key(skill_id))
    if cursor and cursor.cursor:
        return monday(cursor.cursor) + patterns.WEEK
    # Seed and archive replays can have cards before the first scheduled analysis.
    stamp = db.scalar(
        select(func.max(HealingTask.task_started_at))
        .join(AttributionCard)
        .where(HealingTask.skill_id == skill_id)
    )
    return monday(week_of(stamp)) + patterns.WEEK if stamp else None


def _project(
    db: Session, skill_id: str, catalog: dict[str, ProblemPattern],
    who: TrustedCallerIdentity | None,
) -> list[PatternView]:
    end = _analysis_end(db, skill_id)
    if not end:
        return [PatternView.model_validate(p) for p in catalog.values()]
    rows = facts.load(db, facts.task_ids(end - patterns.WINDOW, end, who, skill_id))
    return patterns.project(catalog, rows, end)


@contextmanager
def _receipt_transaction(engine: Engine | None, parent: Session | None) -> Iterator[Session]:
    if parent is not None:
        facts.write_lock(parent)
        yield parent
        return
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
    *, engine: Engine | None = None, db: Session | None = None,
) -> None:
    with _receipt_transaction(engine, db) as transaction:
        lifecycle.mark(transaction, release_id, proposal_ids, activated_at)


def revert_released(
    release_id: str,
    proposal_ids: list[str],
    revert_proposal_status: str,
    *, engine: Engine | None = None, db: Session | None = None,
) -> None:
    with _receipt_transaction(engine, db) as transaction:
        status = ProposalStatus(revert_proposal_status)
        lifecycle.revert(transaction, release_id, proposal_ids, status)


def pattern_titles(
    engine: Engine, ids: list[str], *, caller: TrustedCallerIdentity
) -> dict[str, str]:
    return {k: v.title for k, v in pattern_summaries(engine, ids, caller=caller).items()}
