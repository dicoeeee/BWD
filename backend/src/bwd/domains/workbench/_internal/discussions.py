"""Persistent, ordered human decisions and agent turns for a single improvement item."""

from collections.abc import Iterable, Sequence
from typing import Any
from uuid import uuid4

from sqlalchemy import Engine, func, select, tuple_
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.db import session_factory
from bwd.kernel.errors import ConflictError, ForbiddenError, NotFoundError
from bwd.kernel.models import WorkbenchDiscussion as Thread
from bwd.kernel.models import WorkbenchDiscussionTurn as Turn
from bwd.ports.auth import AuthIdentityPort
from bwd.ports.discussion_agent import DiscussionRef

from . import discussion_history, draft_anchor, facts
from .discussion_material import Materials, Subject, digest
from .discussion_types import (
    DECISIONS,
    Ask,
    Decide,
    DecisionSummary,
    DiscussionView,
    KbCitation,
    TurnView,
)
from .evidence_types import ImprovementList


def thread_for(db: Session, s: Subject) -> Thread | None:
    return db.scalar(
        select(Thread).filter_by(skill_id=s.skill, subject_kind=s.kind, subject_id=s.key)
    )


def history(db: Session, thread: Thread) -> Sequence[Turn]:
    return db.scalars(
        select(Turn).filter_by(discussion_id=thread.discussion_id).order_by(Turn.ordinal)
    ).all()


class Discussions:
    def __init__(self, engine: Engine, materials: Materials):
        self.engine, self.materials = engine, materials
        self.write = session_factory(engine)
        self.read = session_factory(engine.execution_options(isolation_level="REPEATABLE READ"))

    def thread_id(self, turn_id: str) -> str | None:
        with self.read() as db:
            return db.scalar(select(Turn.discussion_id).where(Turn.turn_id == turn_id))

    def allowed(self, db: Session, who: TrustedCallerIdentity, thread: Thread) -> list[Turn]:
        return [
            t
            for t in history(db, thread)
            if self.materials.readable(db, who, thread.skill_id, t.context)
        ]

    def _decision(
        self, db: Session, who: TrustedCallerIdentity, s: Subject, rows: Sequence[Turn]
    ) -> DecisionSummary | None:
        row = next((r for r in reversed(rows) if r.kind in DECISIONS), None)
        if not row:
            return None
        anchor = tuple(row.context.get("origin", s.origin))
        source = (
            s
            if s.origin == anchor
            else self.materials.subject(db, who, s.skill, anchor[0], anchor[1], s.week)
        )
        return DecisionSummary.model_validate(
            dict(
                kind=row.kind,
                text=row.text,
                owner=row.owner,
                current=row.evidence_version == source.version,
            )
        )

    def get(
        self, who: TrustedCallerIdentity, skill: str, kind: str, key: str, week: str | None
    ) -> DiscussionView:
        with self.read() as db:
            s = self.materials.subject(db, who, skill, kind, key, week)
            thread = thread_for(db, s)
            rows = self.allowed(db, who, thread) if thread else []
            related: Iterable[Thread] = (
                db.scalars(
                    select(Thread)
                    .where(
                        Thread.skill_id == skill,
                        Thread.subject_kind == "pattern",
                        Thread.subject_id.in_([key for key in s.family if key != s.key]),
                    )
                    .order_by(Thread.subject_id)
                )
                if s.family
                else []
            )
            return DiscussionView(
                related_patterns=[t.subject_id for t in related if self.allowed(db, who, t)],
                discussion_id=thread.discussion_id if thread and rows else None,
                skill_id=skill,
                title=s.title,
                projects=sorted({v.removeprefix("project:") for v in s.tasks.values()}),
                subject_kind=s.kind,
                subject_id=s.key,
                week_key=s.week,
                evidence_version=s.version,
                adapter=self.materials.settings.discussion_mode,
                references=list(s.refs.values()),
                repo=s.repo,
                base=s.base,
                paths=list(s.files),
                turns=[discussion_history.view_turn(t) for t in rows],
                decision=self._decision(db, who, s, rows),
            )

    def append(
        self,
        who: TrustedCallerIdentity,
        skill: str,
        kind: str,
        key: str,
        week: str | None,
        body: Ask | Decide,
    ) -> TurnView:
        with self.write.begin() as db:
            facts.write_lock(db, self.materials.settings)
            s = self.materials.subject(db, who, skill, kind, key, week, write=True)
            thread = thread_for(db, s)
            if not thread:
                thread = Thread(
                    discussion_id=uuid4().hex, skill_id=skill, subject_kind=s.kind, subject_id=s.key
                )
                db.add(thread)
                db.flush()
            fingerprint = digest([body.model_dump(mode="json"), week, s.origin])
            prior = db.scalar(
                select(Turn).filter_by(
                    discussion_id=thread.discussion_id, actor=who.user_id, client_id=body.client_id
                )
            )
            if prior:
                if not self.materials.readable(db, who, skill, prior.context):
                    raise NotFoundError("Unknown discussion action")
                if prior.request_digest != fingerprint:
                    raise ConflictError("此消息标识已用于其他内容。")
                return discussion_history.view_turn(prior)
            if body.expected_version != s.version:
                raise ConflictError("证据或目标基线已更新，请刷新后核对。")
            rows = self.allowed(db, who, thread)
            target = (
                draft_anchor.target(db, self.materials.settings, who, s)
                if body.kind == "draft"
                else None
            )
            foreign = []
            if body.kind == "draft":
                for condition in discussion_history.conditions(
                    db,
                    skill,
                    thread.discussion_id,
                    s.family,
                    target.proposal_id if target else None,
                ):
                    if condition.discussion_id != thread.discussion_id and self.materials.readable(
                        db, who, skill, condition.context
                    ):
                        foreign.append(condition)
                rows = sorted([*rows, *foreign], key=lambda t: (t.created_at, t.ordinal, t.turn_id))
            selected: list[DiscussionRef] = []
            knowledge: list[dict[str, Any]] = []
            if isinstance(body, Ask):
                for ref in dict.fromkeys(body.references):
                    if ref not in s.refs:
                        raise NotFoundError("Unknown discussion reference")
                    selected.append(s.refs[ref])
                for item in dict.fromkeys(body.knowledge):
                    if f"project:{item.product}/{item.project}" not in s.tasks.values():
                        raise NotFoundError("Unknown discussion source")
                    selected.append(self.materials.knowledge(db, who, item))
                    knowledge.append(item.model_dump())
            elif body.kind in ("awaiting_evidence", "external") and not (body.owner or "").strip():
                raise ConflictError("请填写补证负责人或外部跟踪对象。")
            # Inferences can use earlier turns. Preserve their original grants on every descendant.
            selected_knowledge = list(knowledge)
            parents, human_only, prompt_knowledge = discussion_history.select_history(
                rows, selected_knowledge
            )
            human_only = sorted(set(human_only) | {t.turn_id for t in foreign})
            guards = [r.context for r in parents]
            tasks = dict(s.tasks)
            scopes = set(s.scopes)
            proposals = {key} if kind == "proposal" else set()
            raw_rounds = set(s.raw_rounds)
            review_patterns = set(s.review_patterns)
            targets = {s.repo: set(s.files)}
            for guard in guards:
                for repo, paths in guard.get("targets", [[guard["repo"], guard["paths"]]]):
                    targets.setdefault(repo, set()).update(paths)
                review_patterns.update(guard.get("review_patterns", []))
                proposals.update(guard.get("proposals", []))
                raw_rounds.update(guard.get("raw_rounds", []))
                scopes.update(guard["scopes"])
                scopes.update(guard["tasks"].values())
                tasks.update(guard["tasks"])
                for k in guard["knowledge"]:
                    if k not in knowledge:
                        knowledge.append(k)
            context: dict[str, Any] = dict(
                selected_knowledge=selected_knowledge,
                human_only=human_only,
                prompt_knowledge=prompt_knowledge,
                targets=[[repo, sorted(paths)] for repo, paths in sorted(targets.items())],
                review_patterns=sorted(review_patterns),
                origin=s.origin,
                proposals=sorted(proposals),
                raw_rounds=sorted(raw_rounds),
                refs=[r.model_dump() for r in selected],
                tasks=tasks,
                scopes=sorted(scopes | set(s.tasks.values())),
                knowledge=knowledge,
                repo=s.repo,
                base=s.base,
                paths=list(s.files),
                parents=[r.turn_id for r in parents],
                grant=digest(
                    [who.user_id, sorted(who.allowed_products), sorted(who.allowed_projects)]
                ),
            )
            ordinal = (
                db.scalar(
                    select(func.max(Turn.ordinal)).filter_by(discussion_id=thread.discussion_id)
                )
                or 0
            )
            if body.kind == "draft":
                context["formal_anchor"] = draft_anchor.anchor(target)
                if target and target.proposal_id not in context["proposals"]:
                    context["proposals"] = [*context["proposals"], target.proposal_id]
                context["knowledge_versions"] = draft_anchor.knowledge_versions(
                    db, who, [KbCitation.model_validate(k) for k in prompt_knowledge], current=False
                )
            row = Turn(
                turn_id=uuid4().hex,
                discussion_id=thread.discussion_id,
                ordinal=ordinal + 1,
                client_id=body.client_id,
                actor=who.user_id,
                kind=body.kind,
                state="completed" if isinstance(body, Decide) else "queued",
                text=body.text,
                owner=body.owner
                if isinstance(body, Decide) and body.kind in ("awaiting_evidence", "external")
                else None,
                week_key=s.week,
                evidence_version=s.version,
                request_digest=fingerprint,
                context=context,
            )
            db.add(row)
            db.flush()
            return discussion_history.view_turn(row)

    def retry(
        self,
        who: TrustedCallerIdentity,
        skill: str,
        kind: str,
        key: str,
        week: str | None,
        turn: str,
    ) -> TurnView:
        with self.write.begin() as db:
            facts.write_lock(db, self.materials.settings)
            s = self.materials.subject(db, who, skill, kind, key, week, write=True)
            thread = thread_for(db, s)
            row = db.get(Turn, turn, with_for_update=True)
            if (
                not thread
                or not row
                or row.discussion_id != thread.discussion_id
                or row.actor != who.user_id
                or not self.materials.readable(db, who, skill, row.context)
            ):
                raise NotFoundError("Unknown discussion turn")
            if row.state == "interrupted":
                anchor = row.context.get("origin", s.origin)
                original = self.materials.subject(
                    db, who, s.skill, anchor[0], anchor[1], row.week_key
                )
                if row.evidence_version != original.version or db.scalar(
                    select(Turn.turn_id)
                    .where(Turn.discussion_id == thread.discussion_id, Turn.ordinal > row.ordinal)
                    .limit(1)
                ):
                    raise ConflictError("材料或后续对话已更新，请提交新的追问。")
                row.state, row.error = "queued", None
            return discussion_history.view_turn(row)

    def suppressed(
        self, db: Session, auth: AuthIdentityPort, skill: str, key: str, week: str | None
    ) -> bool:
        row = db.scalar(
            select(Turn)
            .join(Thread)
            .where(
                Thread.skill_id == skill,
                Thread.subject_kind == "pattern",
                Thread.subject_id == key,
                Turn.kind.in_(DECISIONS),
            )
            .order_by(Turn.ordinal.desc())
            .limit(1)
        )
        if not row or row.kind == "reopen":
            return False
        try:
            actor = auth.resolve_user(row.actor)
            subject = self.materials.subject(db, actor, skill, "pattern", key, week, write=True)
            state = self._decision(db, actor, subject, [row])
            return bool(
                state and state.current and self.materials.readable(db, actor, skill, row.context)
            )
        except (NotFoundError, ForbiddenError, ConflictError):
            return False

    def annotate_list(self, who: TrustedCallerIdentity, listing: ImprovementList) -> None:
        items = {
            (
                item.skill_id,
                "pattern" if item.pattern_id else "proposal",
                item.pattern_id or item.proposals[0].proposal_id,
            ): item
            for item in listing.items
        }
        if not items:
            return
        with self.read() as db:
            threads = db.scalars(
                select(Thread)
                .join(Turn)
                .where(
                    Turn.kind.in_(DECISIONS),
                    tuple_(Thread.skill_id, Thread.subject_kind, Thread.subject_id).in_(
                        items.keys()
                    ),
                )
                .distinct()
            )
            for thread in threads:
                key = (thread.skill_id, thread.subject_kind, thread.subject_id)
                try:
                    subject = self.materials.subject(db, who, *key, listing.week_key)
                except (NotFoundError, ConflictError):
                    continue
                items[key].discussion_decision = self._decision(
                    db, who, subject, self.allowed(db, who, thread)
                )
