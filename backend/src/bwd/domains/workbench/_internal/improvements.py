"""Human evidence review and an issue-centric projection over existing records."""

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from bwd.domains.collector.facade import lock_visible_task
from bwd.domains.evaluation.facade import latest_standard_gates
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.db import session_factory
from bwd.kernel.enums import GateStatus, ImprovementLayer, PatternStatus
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import (
    AttributionCard,
    ImprovementProposal,
    PatternEvidenceReview,
    S8CheckReceipt,
    Skill,
)
from bwd.kernel.settings import Settings

from . import evidence_records, facts, patterns, proposal_scope
from .evidence_types import (
    EvidenceCounts,
    EvidenceDecision,
    EvidenceHistory,
    EvidencePage,
    ImprovementItem,
    ImprovementList,
    ProposalLink,
    TaskEvidence,
)
from .skill_scope import authorized, visible_catalog, visible_pattern
from .views import monday, week_of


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
        history = evidence_records.history(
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
                evidence_records.entry(
                    p.pattern_id, p.title, f, history.get((f.card.card_id, p.pattern_id), [])
                )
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
        visible: dict[str, tuple[ProposalLink, int, str | None]] = {}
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
            link.needs_rework = view.status == "draft" and view.latest_return is not None
            visible[link.proposal_id] = (link, view.revision, view.s8a_receipt_id)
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
        receipts = list(
            db.scalars(
                select(S8CheckReceipt)
                .where(
                    S8CheckReceipt.skill_id == skill,
                    S8CheckReceipt.stage == "s8b",
                    S8CheckReceipt.returned_for_rework_json.is_(None),
                    S8CheckReceipt.blocking_error.is_(None),
                )
                .order_by(S8CheckReceipt.created_at.desc(), S8CheckReceipt.receipt_id.desc())
            )
        )
        gates = latest_standard_gates(db, [r.receipt_id for r in receipts])
        for receipt in receipts:
            summary = receipt.check_summary_json
            ids = summary.get("proposal_ids", [])
            if (
                not ids
                or not summary.get("passed")
                or not all(
                    key in visible and visible[key][0].status == "s8b_verified" for key in ids
                )
            ):
                continue
            if any(
                visible[pin["proposal_id"]][2] != pin["s8a_receipt_id"]
                or (
                    pin["revision"] is not None
                    and visible[pin["proposal_id"]][1] != pin["revision"]
                )
                for pin in summary.get("proposal_revisions", [])
                if pin["proposal_id"] in visible
            ):
                continue
            gate = gates.get(receipt.receipt_id)
            if gate:
                for key in ids:
                    link = visible[key][0]
                    if link.evaluation_batch_id is None:
                        link.evaluation_batch_id = gate[0]
                        link.evaluation_status = GateStatus(gate[1]) if gate[1] else None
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
            records = evidence_records.history(
                db, [f.card.card_id for f in members if f.card], who, catalog
            )
            entries = [
                evidence_records.entry(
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

    def archived(
        self,
        who: TrustedCallerIdentity,
        skill: str,
        pattern: str,
        week: str | None,
        offset: int,
        limit: int,
    ) -> EvidenceHistory:
        with self.read() as db:
            visible_pattern(db, who, pattern, skill)
            catalog = visible_catalog(db, skill, who)
            root = patterns.survivor(catalog, pattern)
            family = [key for key in catalog if patterns.survivor(catalog, key) == root]
            _, week = self._week(db, who, [skill], week)
            return evidence_records.archive_page(db, who, skill, root, family, week, offset, limit)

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
            if not rows or not rows[0].card:
                raise NotFoundError("Unknown problem evidence")
            f = rows[0]
            assert f.card
            member = f.card.pattern_id
            if member and member not in catalog:
                raise NotFoundError("Unknown problem evidence")
            if (
                not member
                or not patterns.eligible(f)
                or patterns.survivor(catalog, member) != root.pattern_id
            ):
                raise ConflictError("Task is no longer part of this problem's current evidence")
            records = evidence_records.history(db, [card_id], who, catalog).get(
                (card_id, root.pattern_id), []
            )
            entry = evidence_records.entry(root.pattern_id, root.title, f, records)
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
                    "week_key": week_of(f.task.task_started_at),
                    "judgement": f.card.root_cause,
                    "round": selected.model_dump(),
                },
            )
            db.add(row)
            db.flush()
            return evidence_records.entry(root.pattern_id, root.title, f, [row, *records])
