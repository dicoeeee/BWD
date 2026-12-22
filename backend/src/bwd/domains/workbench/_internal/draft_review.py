"""Preview a completed draft and atomically transfer its exact content into S8a."""

from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.enums import ProposalStatus
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import AttributionCard, ImprovementProposal, ProposalRevision
from bwd.kernel.models import WorkbenchDiscussion as Thread
from bwd.kernel.models import WorkbenchDiscussionTurn as Turn

from . import draft_anchor, draft_comparison, facts, proposal_scope, revision_store, s8_checks
from .discussion_history import conditions, view_turn
from .discussion_material import Subject, digest
from .discussion_types import KbCitation, TurnView
from .discussions import Discussions
from .proposal_types import ManualProposal
from .revision_types import AppliedRevision, DraftExpectation, DraftPreview
from .s7_submission import S7Submission
from .skill_scope import authorized, visible_pattern


@dataclass
class ReviewMaterial:
    turn: Turn
    subject: Subject
    proposal: ImprovementProposal | None
    preview: DraftPreview


class DraftReviews:
    def __init__(self, submissions: S7Submission, discussions: Discussions):
        self.submissions, self.discussions = submissions, discussions
        self.cfg = submissions.cfg

    def _source(self, db: Session, who: TrustedCallerIdentity, turn: Turn, skill: str) -> Subject:
        thread = db.get_one(Thread, turn.discussion_id)
        if thread.skill_id != skill or not self.discussions.materials.readable(
            db, who, skill, turn.context
        ):
            raise NotFoundError("Unknown review draft")
        if thread.subject_kind == "pattern":
            visible_pattern(db, who, thread.subject_id, skill)
        kind, key = turn.context.get("origin", (thread.subject_kind, thread.subject_id))
        return self.discussions.materials.subject(db, who, skill, kind, key, turn.week_key)

    def _constraint_conflict(
        self,
        db: Session,
        who: TrustedCallerIdentity,
        subject: Subject,
        turn: Turn,
        target: ImprovementProposal | None,
    ) -> str | None:
        included = set(turn.context["parents"])
        relevant = conditions(
            db,
            subject.skill,
            turn.discussion_id,
            subject.family,
            target.proposal_id if target else None,
        )
        for condition in reversed(relevant):
            if condition.turn_id in included:
                continue
            if self.discussions.materials.readable(db, who, subject.skill, condition.context):
                return f"人工约束已有变化：{condition.text}。请按当前条件重新起草。"
            # Dropping an unreadable condition from the transcript must not authorize a write.
            return "当前授权材料不足以确认这份草案仍适用，请重新核对。"
        return None

    def _knowledge_changed(self, db: Session, who: TrustedCallerIdentity, turn: Turn) -> bool:
        items = [
            KbCitation.model_validate(k)
            for k in turn.context.get("prompt_knowledge", turn.context["knowledge"])
        ]
        pinned: list[str] = turn.context.get("knowledge_versions", [])
        return draft_anchor.knowledge_versions(db, who, items) != pinned

    def _material(
        self, db: Session, who: TrustedCallerIdentity, skill: str, key: str
    ) -> ReviewMaterial:
        owner = authorized(db, skill, who)
        turn = db.get(Turn, key)
        if (
            not turn
            or turn.kind != "draft"
            or turn.state != "completed"
            or not turn.result
            or not turn.result.get("diff")
        ):
            raise NotFoundError("Unknown completed review draft")
        subject = self._source(db, who, turn, skill)
        conflicts: list[str] = []
        try:
            target = draft_anchor.target(
                db,
                self.cfg,
                who,
                subject,
                preferred=turn.context.get("formal_anchor", {}).get("proposal_id"),
            )
        except draft_anchor.AmbiguousTarget as exc:
            target = None
            conflicts.append(str(exc))
        existing = db.scalar(select(ProposalRevision).where(ProposalRevision.turn_id == key))
        if existing and not revision_store.visible(db, self.cfg, who, skill, existing):
            raise NotFoundError("Unknown review draft")
        current = draft_anchor.anchor(target)
        old = turn.context.get("formal_anchor")
        expected = (
            draft_anchor.expectation(
                old, turn.context["base"], s8_checks.sha(turn.result["diff"].encode())
            )
            if old is not None
            else None
        )
        paths = list(turn.result.get("changed_paths", []))
        if self._knowledge_changed(db, who, turn):
            conflicts.append("引用的知识或案例已有更新，请在研判中重新引用当前版本后起草。")
        if old is None or not paths:
            conflicts.append("早期草案缺少起草时的方案版本或文件清单，请重新起草。")
        if condition := self._constraint_conflict(db, who, subject, turn, target):
            conflicts.append(condition)
        if subject.base != turn.context["base"]:
            conflicts.append("目标仓基线已更新，请在当前基线上重新起草。")
        if old is not None and old != current:
            conflicts.append("正式方案的版本、评审状态或预检回执已变化。")
        if subject.version != turn.evidence_version:
            conflicts.append("起草时的证据或方案内容已更新。")
        if target and (
            target.status
            not in ("draft", "pending_review", "s8a_blocked", "NEEDS_SPEC_REVIEW", "approved")
            or target.recommended_eval_tags.get("pending_s7_generation")
        ):
            conflicts.append("当前方案已结束单项评审。")
        if target and (
            target.recommended_eval_tags["target_repo"] != subject.repo
            or not set(paths) <= set(target.target_files)
        ):
            conflicts.append("当前方案的目标文件与这份草案不同，请从目标方案重新起草。")
        if not owner.eval_dir or owner.status != "active":
            conflicts.append("正式预检需要启用的 Skill 和已登记的评测套件。")
        if not target and not subject.tasks:
            conflicts.append("当前问题缺少可用于正式评审的任务证据。")
        preview = DraftPreview(
            title=subject.title,
            origin_kind=subject.origin[0],
            origin_id=subject.origin[1],
            week_key=turn.week_key,
            turn=view_turn(turn),
            expected=expected,
            current_diff=target.git_diff_text if target else None,
            current_proposal_id=target.proposal_id if target else None,
            current_revision=revision_store.number(target) if target else 0,
            current_base=subject.base,
            changed_paths=paths,
            can_apply=who.is_bwd_reviewer and not conflicts and not existing,
            conflicts=conflicts,
            applied=revision_store.project(existing) if existing else None,
        )
        if existing:
            applied_to = db.get_one(ImprovementProposal, existing.proposal_id)
            proposal_scope.require_view(db, self.cfg, applied_to, who)
            preview.applied_current_revision = revision_store.number(applied_to)
            preview.applied_current_status = ProposalStatus(applied_to.status)
        return ReviewMaterial(turn, subject, target, preview)

    def preview(self, who: TrustedCallerIdentity, skill: str, key: str) -> DraftPreview:
        with self.discussions.read() as db:
            data = self._material(db, who, skill, key)
            preview, row = data.preview, data.proposal
            patch = preview.turn.diff
            if (
                patch
                and row
                and row.recommended_eval_tags["target_repo"] == preview.turn.repo
                and preview.changed_paths
                and proposal_scope.context_visible(
                    db,
                    self.cfg,
                    who,
                    skill,
                    dict(
                        repo=preview.turn.repo,
                        paths=sorted(set(row.target_files) | set(preview.changed_paths)),
                        scopes=[],
                        tasks={},
                        knowledge=[],
                    ),
                )
            ):
                preview.replacement_diff = draft_comparison.compare(
                    self.submissions.s8.git,
                    preview.turn.repo,
                    (
                        row.recommended_eval_tags["base_version"],
                        row.git_diff_text,
                        row.target_files,
                    ),
                    (preview.turn.base, patch, preview.changed_paths),
                )
            elif row is None:
                preview.replacement_diff = patch
            return preview

    def apply(
        self, who: TrustedCallerIdentity, skill: str, key: str, body: DraftExpectation
    ) -> AppliedRevision:
        proposal_scope.reviewer(who)
        with self.submissions.sessions.begin() as db:
            facts.write_lock(db, self.cfg)
            authorized(db, skill, who, active=True)
            data = self._material(db, who, skill, key)
            preview, subject, turn, row = data.preview, data.subject, data.turn, data.proposal
            request = digest(body.model_dump(mode="json"))
            if preview.applied:
                stored = db.get_one(
                    ProposalRevision, (preview.applied.proposal_id, preview.applied.revision)
                )
                proposal_scope.require_view(
                    db,
                    self.cfg,
                    db.get_one(ImprovementProposal, stored.proposal_id),
                    who,
                    write=True,
                )
                if request != stored.request_digest:
                    raise ConflictError("该轮已带入评审，请核对已生成的正式修订。")
                return preview.applied
            if preview.conflicts:
                raise ConflictError(" ".join(preview.conflicts))
            if body != preview.expected:
                raise ConflictError("选中的草案、目标基线或预期方案版本不匹配。")
            self.submissions.s8.require_suite(db, skill)
            patch = preview.turn.diff
            assert patch is not None
            if row:
                proposal_scope.require_view(db, self.cfg, row, who, write=True)
                revision_store.remember_existing(db, row)
                row.git_diff_text = patch
                row.target_files = preview.changed_paths
                row.spec_review_items = None
                row.reviewer_note = None
                row.recommended_eval_tags = {
                    k: v
                    for k, v in row.recommended_eval_tags.items()
                    if k
                    not in ("approval_record", "approved_s8a_receipt_id", "draft_approval_guard")
                } | {"base_version": subject.base}
                self.submissions.check(db, row)
            else:
                ids = tuple(
                    db.scalars(
                        select(AttributionCard.card_id).where(
                            AttributionCard.pattern_id.in_(subject.family),
                            AttributionCard.healing_task_id.in_(subject.tasks),
                        )
                    )
                )
                row = self.submissions.prepare(
                    db,
                    ManualProposal(
                        skill_id=skill,
                        pattern_id=subject.survivor or subject.key,
                        week_key=turn.week_key,
                        revision_reason=subject.title,
                        target_repo=subject.repo,
                        base_version=subject.base,
                        target_files=tuple(preview.changed_paths),
                        git_diff_text=patch,
                        evidence_card_ids=ids,
                    ),
                    who,
                )
            sources = list(
                dict.fromkeys([*row.recommended_eval_tags.get("draft_source_turns", []), key])
            )
            row.recommended_eval_tags = row.recommended_eval_tags | {
                "draft_source_turns": sources,
                "current_draft_turn": key,
            }
            stored = revision_store.record(
                db, row, who.user_id, turn_id=key, request_digest=request
            )
            fresh = self._source(db, who, turn, skill)
            if (
                fresh.base != turn.context["base"]
                or fresh.repo != subject.repo
                or fresh.evidence != subject.evidence
                or self._knowledge_changed(db, who, turn)
            ):
                raise ConflictError("预检期间目标基线或证据已更新，请重新起草。")
            if condition := self._constraint_conflict(db, who, fresh, turn, row):
                raise ConflictError(condition)

            row.recommended_eval_tags = row.recommended_eval_tags | {
                "draft_approval_guard": {"turn": key, "evidence": fresh.version, "base": fresh.base}
            }
            return revision_store.project(stored)

    def validate_approval(
        self, db: Session, who: TrustedCallerIdentity, proposal: ImprovementProposal
    ) -> None:
        guard = proposal.recommended_eval_tags.get("draft_approval_guard")
        if not guard:
            return
        turn = db.get_one(Turn, guard["turn"])
        s = self._source(db, who, turn, proposal.skill_id)
        if condition := self._constraint_conflict(db, who, s, turn, proposal):
            raise ConflictError(condition)
        if (
            s.base != guard["base"]
            or s.version != guard["evidence"]
            or self._knowledge_changed(db, who, turn)
        ):
            raise ConflictError("正式修订的证据、人工约束或文件基线已变化，请重新核对并起草。")

    def history(self, who: TrustedCallerIdentity, skill: str, key: str) -> list[AppliedRevision]:
        with self.discussions.read() as db:
            authorized(db, skill, who)
            row = db.get(ImprovementProposal, key)
            if not row or row.skill_id != skill:
                raise NotFoundError("Unknown proposal")
            proposal_scope.require_view(db, self.cfg, row, who)
            return revision_store.history(db, self.cfg, who, skill, key)

    def choices(self, who: TrustedCallerIdentity, skill: str, key: str) -> list[TurnView]:
        with self.discussions.read() as db:
            authorized(db, skill, who)
            row = db.get(ImprovementProposal, key)
            if not row or row.skill_id != skill:
                raise NotFoundError("Unknown proposal")
            proposal_scope.require_view(db, self.cfg, row, who)
            adopted = select(ProposalRevision.turn_id).where(ProposalRevision.proposal_id == key)
            turns = db.scalars(
                select(Turn)
                .join(Thread)
                .where(
                    Thread.skill_id == skill,
                    Turn.kind == "draft",
                    Turn.state == "completed",
                    or_(
                        Turn.context["formal_anchor"]["proposal_id"].astext == key,
                        Turn.context["origin"] == ["proposal", key],
                        Turn.turn_id.in_(adopted),
                    ),
                )
                .order_by(Turn.created_at.desc(), Turn.turn_id)
            )
            return [
                view_turn(t)
                for t in turns
                if self.discussions.materials.readable(db, who, skill, t.context)
            ]
