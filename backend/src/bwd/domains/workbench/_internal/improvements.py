"""Human evidence review and an issue-centric projection over existing records."""

import hashlib
import json
from collections import defaultdict

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from bwd.domains.collector.facade import lock_visible_task
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.db import session_factory
from bwd.kernel.enums import EvidenceVerdict, ImprovementLayer, PatternStatus
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import (
    AttributionCard,
    ImprovementProposal,
    PatternEvidenceReview,
    ProblemPattern,
    Skill,
)
from bwd.kernel.settings import Settings

from . import facts, patterns, proposal_scope
from .evidence_types import (
    EvidenceCounts,
    EvidenceDecision,
    EvidencePage,
    EvidenceRecord,
    EvidenceRound,
    ImprovementItem,
    ImprovementList,
    ProposalLink,
    TaskEvidence,
)
from .skill_scope import authorized, visible_catalog, visible_pattern
from .views import monday


def _rounds(f: facts.Facts) -> list[EvidenceRound]:
    return [
        EvidenceRound(
            round_no=r.round_no,
            invocation_id=r.invocation_id,
            sections=r.parsed_report_sections or {},
            artifacts=r.artifacts_uris,
            outer_status=r.outer_verify_status,
            outer_run=r.outer_verify_run_id,
        )
        for r in f.rounds
    ]


def _source(key: str, title: str, f: facts.Facts, rounds: list[EvidenceRound]) -> str:
    assert f.card
    content = [
        key,
        title,
        f.card.pattern_id,
        f.card.root_cause,
        f.card.evidence_refs,
        f.task.product_id,
        f.task.project_id,
        f.task.skill_id,
        f.task.skill_version,
        f.task.bwd_snapshot_id,
        [r.model_dump() for r in rounds],
    ]
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def _history(
    db: Session, ids: list[str], who: TrustedCallerIdentity, catalog: dict[str, ProblemPattern]
) -> dict[tuple[str, str], list[PatternEvidenceReview]]:
    result: dict[tuple[str, str], list[PatternEvidenceReview]] = defaultdict(list)
    if ids:
        for r in db.scalars(
            select(PatternEvidenceReview)
            .where(PatternEvidenceReview.card_id.in_(ids))
            .order_by(PatternEvidenceReview.revision.desc())
        ):
            if r.pattern_id in catalog and who.can_read(r.archive["scope"]):
                result[(r.card_id, patterns.survivor(catalog, r.pattern_id))].append(r)
    return result


def _entry(
    key: str, title: str, f: facts.Facts, records: list[PatternEvidenceReview]
) -> TaskEvidence:
    assert f.card
    rounds = _rounds(f)
    version = _source(key, title, f, rounds)
    history = [
        EvidenceRecord(
            revision=r.revision,
            pattern_id=r.pattern_id,
            verdict=EvidenceVerdict(r.verdict),
            reviewed_by=r.reviewed_by,
            note=r.note,
            source_version=r.source_version,
            created_at=r.created_at,
            judgement=r.archive["judgement"],
            round=EvidenceRound.model_validate(r.archive["round"]),
        )
        for r in records
    ]
    current = history[0] if history and history[0].source_version == version else None
    return TaskEvidence(
        card_id=f.card.card_id,
        task_id=f.key,
        root_cause=f.card.root_cause,
        source_version=version,
        revision=history[0].revision if history else 0,
        verdict=current.verdict if current else EvidenceVerdict.PENDING,
        rounds=rounds,
        history=history,
    )


def _counts(total: int, items: list[TaskEvidence]) -> EvidenceCounts:
    return EvidenceCounts(
        eligible_tasks=total,
        hits=len(items),
        supports=sum(e.verdict == "supports" for e in items),
        refutes=sum(e.verdict == "refutes" for e in items),
        pending=sum(e.verdict == "pending" for e in items),
    )


class Improvements:
    def __init__(self, engine: Engine, settings: Settings) -> None:
        self.read = session_factory(engine.execution_options(isolation_level="REPEATABLE READ"))
        self.write = session_factory(engine)
        self.settings = settings

    @staticmethod
    def _week(
        db: Session, who: TrustedCallerIdentity, skills: list[str], week: str | None
    ) -> tuple[list[str], str | None]:
        weeks = sorted({w for s in skills for w in facts.available_weeks(db, who, s)}, reverse=True)
        return weeks, week or next(iter(weeks), None)

    @staticmethod
    def _week_rows(
        db: Session, who: TrustedCallerIdentity, skill: str, week: str | None
    ) -> list[facts.Facts]:
        return (
            facts.load(db, facts.task_ids(monday(week), monday(week) + patterns.WEEK, who, skill))
            if week
            else []
        )

    def listing(self, who: TrustedCallerIdentity, skill: str, week: str | None) -> ImprovementList:
        with self.read() as db:
            skills = (
                [
                    s.skill_id
                    for s in db.scalars(select(Skill).order_by(Skill.skill_id))
                    if who.can_read(s.access_scope)
                ]
                if skill == "all"
                else [authorized(db, skill, who).skill_id]
            )
            weeks, week = self._week(db, who, skills, week)
            items: list[ImprovementItem] = []
            for key in skills:
                items.extend(self._items(db, who, key, week))
            return ImprovementList(week_key=week, available_weeks=weeks, items=items)

    def _items(
        self, db: Session, who: TrustedCallerIdentity, skill: str, week: str | None
    ) -> list[ImprovementItem]:
        catalog = visible_catalog(db, skill, who)
        rows = self._week_rows(db, who, skill, week)
        total = sum(not f.excluded for f in rows)
        groups = patterns.grouped(
            catalog, [f for f in rows if f.card and f.card.pattern_id in catalog]
        )
        history = _history(
            db,
            [f.card.card_id for members in groups.values() for f in members if f.card],
            who,
            catalog,
        )
        roots = {}
        for p in catalog.values():
            if p.merged_into_pattern_id:
                continue
            members = [
                _entry(p.pattern_id, p.title, f, history.get((f.card.card_id, p.pattern_id), []))
                for f in groups.get(p.pattern_id, [])
                if f.card
            ]
            roots[p.pattern_id] = ImprovementItem(
                **_counts(total, members).model_dump(),
                skill_id=skill,
                pattern_id=p.pattern_id,
                title=p.title,
                layer=ImprovementLayer(p.improvement_layer),
                status=PatternStatus(p.status),
                release_id=p.linked_release_id,
                proposals=[],
                affected_projects=sorted(
                    {
                        f"{f.task.product_id}/{f.task.project_id}"
                        for f in groups.get(p.pattern_id, [])
                    }
                ),
            )
        manual = []
        for proposal in db.scalars(
            select(ImprovementProposal)
            .where(ImprovementProposal.skill_id == skill)
            .order_by(ImprovementProposal.updated_at.desc(), ImprovementProposal.proposal_id)
        ):
            if proposal.pattern_id is not None and proposal.pattern_id not in catalog:
                continue
            view = proposal_scope.view(db, self.settings, proposal, who)
            if not view:
                continue
            link = ProposalLink(
                proposal_id=view.proposal_id,
                title=view.title,
                status=view.status,
                target_repo=view.target_repo,
            )
            if proposal.pattern_id:
                roots[patterns.survivor(catalog, proposal.pattern_id)].proposals.append(link)
            else:
                manual.append(
                    ImprovementItem(
                        skill_id=skill,
                        pattern_id=None,
                        title=view.title,
                        layer=ImprovementLayer(view.improvement_layer),
                        status=None,
                        release_id=None,
                        proposals=[link],
                    )
                )
        return [*roots.values(), *manual]

    def evidence(
        self,
        who: TrustedCallerIdentity,
        skill: str,
        pattern: str,
        week: str | None,
        offset: int,
        limit: int,
    ) -> EvidencePage:
        with self.read() as db:
            visible_pattern(db, who, pattern, skill)
            catalog = visible_catalog(db, skill, who)
            root = catalog[patterns.survivor(catalog, pattern)]
            weeks, week = self._week(db, who, [skill], week)
            rows = self._week_rows(db, who, skill, week)
            scoped = [f for f in rows if f.card and f.card.pattern_id in catalog]
            members = patterns.grouped(catalog, scoped).get(root.pattern_id, [])
            records = _history(db, [f.card.card_id for f in members if f.card], who, catalog)
            entries = [
                _entry(
                    root.pattern_id,
                    root.title,
                    f,
                    records.get((f.card.card_id, root.pattern_id), []),
                )
                for f in members
                if f.card
            ]
            return EvidencePage(
                **_counts(sum(not f.excluded for f in rows), entries).model_dump(),
                skill_id=skill,
                pattern_id=root.pattern_id,
                title=root.title,
                week_key=week,
                available_weeks=weeks,
                offset=offset,
                items=entries[offset : offset + limit],
            )

    def decide(
        self, who: TrustedCallerIdentity, pattern: str, card_id: str, body: EvidenceDecision
    ) -> TaskEvidence:
        proposal_scope.reviewer(who)
        with self.write.begin() as db:
            facts.write_lock(db, self.settings)
            authorized(db, body.skill_id, who, active=True)
            visible_pattern(db, who, pattern, body.skill_id)
            catalog = visible_catalog(db, body.skill_id, who)
            root = catalog[patterns.survivor(catalog, pattern)]
            ids = select(AttributionCard.healing_task_id).where(
                AttributionCard.card_id == card_id,
                AttributionCard.healing_task_id.in_(facts.scoped_tasks(who, body.skill_id)),
            )
            task_id = db.scalar(ids.with_for_update())
            if task_id is None or not lock_visible_task(db, who, task_id):
                raise NotFoundError("Unknown problem evidence")
            rows = facts.load(db, ids)
            if (
                not rows
                or not rows[0].card
                or rows[0].card.pattern_id not in catalog
                or not patterns.eligible(rows[0])
            ):
                raise NotFoundError("Unknown problem evidence")
            f = rows[0]
            assert f.card and f.card.pattern_id
            if patterns.survivor(catalog, f.card.pattern_id) != root.pattern_id:
                raise NotFoundError("Unknown problem evidence")
            records = _history(db, [card_id], who, catalog).get((card_id, root.pattern_id), [])
            entry = _entry(root.pattern_id, root.title, f, records)
            if (body.expected_source, body.expected_revision) != (
                entry.source_version,
                entry.revision,
            ):
                raise ConflictError("Evidence or human decision changed")
            selected = next((r for r in entry.rounds if r.round_no == body.round_no), None)
            if selected is None:
                raise ConflictError("Cited round no longer exists")
            previous = (
                db.scalar(
                    select(PatternEvidenceReview.revision)
                    .where(PatternEvidenceReview.card_id == card_id)
                    .order_by(PatternEvidenceReview.revision.desc())
                    .limit(1)
                )
                or 0
            )
            row = PatternEvidenceReview(
                card_id=card_id,
                revision=previous + 1,
                pattern_id=root.pattern_id,
                source_version=entry.source_version,
                verdict=body.verdict,
                note=body.note.strip(),
                reviewed_by=who.user_id,
                archive={
                    "scope": f"project:{f.task.product_id}/{f.task.project_id}",
                    "judgement": f.card.root_cause,
                    "round": selected.model_dump(),
                },
            )
            db.add(row)
            db.flush()
            return _entry(root.pattern_id, root.title, f, [row, *records])
