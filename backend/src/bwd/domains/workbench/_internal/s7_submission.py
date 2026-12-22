"""Durable S7 reservations and optimistic publication of single-proposal checks."""

from collections.abc import Iterable, Sequence
from contextlib import nullcontext
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import Connection, Engine, select
from sqlalchemy.orm import Session, sessionmaker

from bwd.domains.kb.facade import file_access_scopes
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import (
    AttributionCard,
    HealingTask,
    ImprovementProposal,
    ProblemPattern,
)
from bwd.kernel.skills import DEFAULT_SKILL
from bwd.ports.agent_runtime import AgentRuntimePort
from bwd.ports.auth import AuthIdentityPort

from . import (
    facts,
    lifecycle,
    patterns,
    proposal_scope,
    revision_store,
    s7,
    s7_reservation,
)
from .discussions import Discussions
from .proposal_types import ManualProposal, ProposalView
from .s8_runner import S8Runner
from .skill_scope import authorized, visible_pattern
from .views import week_of


class S7Submission:
    def __init__(
        self,
        engine: Engine | Connection,
        agent: AgentRuntimePort,
        runner: S8Runner,
        identities: AuthIdentityPort | None = None,
        discussions: Discussions | None = None,
    ):
        self.engine, self.identities, self.discussions = engine, identities, discussions
        self.sessions = sessionmaker(bind=engine, expire_on_commit=False)
        self.agent, self.s8, self.cfg = agent, runner, runner.config

    def prepare(
        self,
        db: Session,
        body: ManualProposal,
        who: TrustedCallerIdentity | None,
        *,
        key: str | None = None,
        reserve: bool = False,
    ) -> ImprovementProposal:
        skill = authorized(db, body.skill_id, who, active=True)
        repo, files = body.target_repo, list(body.target_files)
        grants = [proposal_scope.scope(self.cfg, repo, p, skill) for p in files]
        if who and not all(who.can_read(g) for g in grants):
            raise NotFoundError("Unknown target repository or project")
        ids = list(dict.fromkeys(body.evidence_card_ids))
        related_patterns: list[str] = []
        pattern = None
        if body.pattern_id:
            pattern = (
                visible_pattern(db, who, body.pattern_id, skill.skill_id)
                if who is not None
                else db.get(ProblemPattern, body.pattern_id)
            )
            if pattern and pattern.skill_id != skill.skill_id:
                raise ConflictError("Pattern belongs to a different Skill")
            if not pattern or pattern.merged_into_pattern_id:
                raise NotFoundError("Unknown active pattern")
            related_patterns = s7.family(patterns.library(db, skill.skill_id), body.pattern_id)
            related = set(
                db.scalars(
                    select(AttributionCard.card_id).where(
                        AttributionCard.healing_task_id.in_(
                            facts.scoped_tasks(skill_id=skill.skill_id)
                        ),
                        AttributionCard.pattern_id.in_(related_patterns),
                    )
                )
            )
            if who and not ids:
                ids = [
                    c.card_id
                    for c in proposal_scope.cards(db, sorted(related), who, skill.skill_id)
                ]
            if who and (not ids or not set(ids) <= related):
                raise NotFoundError("No visible evidence for this pattern")
        if len(proposal_scope.cards(db, ids, who, skill.skill_id, lock=True)) != len(ids):
            raise NotFoundError("Unknown source evidence")
        week = body.week_key or week_of(datetime.now(UTC))
        if pattern and pattern.status in lifecycle.OBSERVATION:
            raise ConflictError("Pattern is in release observation")
        if related_patterns and s7.occupied(
            db, related_patterns, week, manual=who is not None, skill_id=skill.skill_id
        ):
            raise ConflictError("Pattern already has a proposal")
        base = self.s8.git.resolve_commit(repo, body.base_version)
        file_scopes = []
        if repo in self.s8.kb.repo_ids:
            file_scopes = file_access_scopes(self.s8.git.read_tree(repo, base), files)
            if who and not all(who.can_read(s) for s in file_scopes):
                raise NotFoundError("Unknown source file")
        row = ImprovementProposal(
            skill_id=skill.skill_id,
            proposal_id=key or "prop-" + uuid4().hex,
            week_key=week,
            pattern_id=body.pattern_id,
            title=body.revision_reason or f"Review {repo}/{files[0]}",
            improvement_layer=proposal_scope.layer(skill, repo, files[0]),
            status="draft",
            risk_level="medium",
            target_files=files,
            git_diff_text=body.git_diff_text or "",
            recommended_eval_tags=dict(
                target_repo=repo,
                base_version=base,
                target_scopes=dict(zip(files, grants, strict=True)),
                file_scopes=file_scopes,
                evidence_card_ids=ids,
                rules=[r.model_dump(mode="json") for r in body.recommended_eval_tags],
            ),
        )
        if body.change_rationale:
            evidence_projects: Iterable[Sequence[str]] = (
                db.execute(
                    select(HealingTask.product_id, HealingTask.project_id)
                    .join(
                        AttributionCard,
                        AttributionCard.healing_task_id == HealingTask.healing_task_id,
                    )
                    .where(AttributionCard.card_id.in_(ids))
                    .distinct()
                )
                if ids
                else []
            )
            row.recommended_eval_tags.update(
                change_rationale=body.change_rationale,
                rationale_scopes=sorted(
                    f"project:{product}/{project}" for product, project in evidence_projects
                ),
            )
        if reserve:
            row.recommended_eval_tags[s7_reservation.FLAG] = True
        db.add(row)
        db.flush()  # Reserve before the first external effect, under WORKBENCH_LOCK.
        if reserve:
            return row
        if body.git_diff_text is None:
            with self.s8.git.open_worktree(repo, base) as tree:
                generated = self.agent.generate_git_diff(tree, s7.prompt(db, row), files)
            row.git_diff_text = generated.diff_text
            if generated.modified_files:
                if not set(generated.modified_files) <= set(files):
                    raise ConflictError("Generated Diff escaped its target")
                row.target_files = list(generated.modified_files)
        self.check(db, row)
        return row

    def check(self, db: Session, row: ImprovementProposal) -> None:
        receipt = self.s8.run(db, [row])
        row.s8a_receipt_id = receipt.receipt_id
        row.status = (
            "NEEDS_SPEC_REVIEW"
            if receipt.drift_detected
            else ("s8a_blocked" if receipt.blocking_error else "pending_review")
        )
        lifecycle.reflect_status(db, row)

    def submit(
        self, who: TrustedCallerIdentity, body: ManualProposal, *, proposal_id: str | None = None
    ) -> ProposalView:
        proposal_scope.reviewer(who)
        row = self._deliver(body, who, proposal_id)
        assert row is not None
        with self.sessions() as db:
            return proposal_scope.require_view(
                db, self.cfg, db.get_one(ImprovementProposal, row), who
            )

    def _deliver(
        self,
        body: ManualProposal,
        who: TrustedCallerIdentity | None,
        key: str | None = None,
        *,
        automatic: bool = False,
    ) -> str | None:
        key = key or "prop-" + uuid4().hex
        external = body.git_diff_text is None and isinstance(self.engine, Engine)
        if (
            body.git_diff_text is None
            and not external
            and self.cfg.adapter_modes["agent_runtime"] != "stub"
        ):
            raise ConflictError("Real S7 generation requires a worker-owned database connection")
        with (
            s7_reservation.lease(self.engine, key)
            if isinstance(self.engine, Engine) and external
            else nullcontext()
        ):
            with self.sessions.begin() as db:
                facts.write_lock(db, self.cfg)
                s7_reservation.discard_orphans(db, body.skill_id)
                if automatic and body.pattern_id:
                    family = s7.family(patterns.library(db, body.skill_id), body.pattern_id)
                    if s7.occupied(
                        db, family, body.week_key or "", manual=False, skill_id=body.skill_id
                    ):
                        return None
                    if (
                        self.discussions
                        and self.identities
                        and self.discussions.suppressed(
                            db, self.identities, body.skill_id, body.pattern_id, body.week_key
                        )
                    ):
                        return None
                row = self.prepare(db, body, who, key=key, reserve=external)
                if not external:
                    revision_store.record(db, row, who.user_id if who else None)
                    return row.proposal_id
                original = s7.prompt(db, row)
                base = row.recommended_eval_tags["base_version"]
            try:
                with self.s8.git.open_worktree(body.target_repo, base) as tree:
                    generated = self.agent.generate_git_diff(
                        tree, original, list(body.target_files)
                    )
                with self.sessions.begin() as db:
                    facts.write_lock(db, self.cfg)
                    row = db.get_one(ImprovementProposal, key, with_for_update=True)
                    if row.status != "draft" or not row.recommended_eval_tags.get(
                        s7_reservation.FLAG
                    ):
                        raise ConflictError("S7 reservation was replaced")
                    actor = (
                        self.identities.resolve_user(who.user_id)
                        if who and self.identities
                        else who
                    )
                    authorized(db, body.skill_id, actor, active=True)
                    if actor:
                        proposal_scope.reviewer(actor)
                    if body.pattern_id:
                        pattern = (
                            visible_pattern(db, actor, body.pattern_id, body.skill_id)
                            if actor
                            else db.get(ProblemPattern, body.pattern_id)
                        )
                        if (
                            not pattern
                            or pattern.merged_into_pattern_id
                            or pattern.status in lifecycle.OBSERVATION
                        ):
                            raise ConflictError("Problem changed during S7 generation")
                        family = s7.family(patterns.library(db, body.skill_id), body.pattern_id)
                        cards = row.recommended_eval_tags["evidence_card_ids"]
                        members = db.scalars(
                            select(AttributionCard.card_id).where(
                                AttributionCard.card_id.in_(cards),
                                AttributionCard.pattern_id.in_(family),
                            )
                        )
                        changed = set(members) != set(cards)
                        paused = (
                            automatic
                            and self.discussions
                            and self.identities
                            and self.discussions.suppressed(
                                db, self.identities, body.skill_id, body.pattern_id, body.week_key
                            )
                        )
                        if automatic and (changed or paused):
                            db.delete(row)
                            return None
                        if changed:
                            raise ConflictError("Evidence moved to another problem")
                    if (
                        original != s7.prompt(db, row)
                        or self.s8.git.resolve_commit(body.target_repo, body.base_version) != base
                    ):
                        raise ConflictError("Evidence or target changed during S7 generation")
                    if not set(generated.modified_files) <= set(body.target_files):
                        raise ConflictError("Generated Diff escaped its target")
                    row.recommended_eval_tags = {
                        k: v
                        for k, v in row.recommended_eval_tags.items()
                        if k != s7_reservation.FLAG
                    }
                    if actor:
                        proposal_scope.require_view(db, self.cfg, row, actor, write=True)
                    row.git_diff_text = generated.diff_text
                    if generated.modified_files:
                        row.target_files = list(generated.modified_files)
                    self.check(db, row)
                    revision_store.record(db, row, who.user_id if who else None)
                return key
            except Exception:
                with self.sessions.begin() as db:
                    facts.write_lock(db, self.cfg)
                    reserved = db.get(ImprovementProposal, key)
                    if (
                        reserved
                        and reserved.status == "draft"
                        and reserved.recommended_eval_tags.get(s7_reservation.FLAG)
                    ):
                        db.delete(reserved)
                raise

    def generate(
        self, week: str, who: TrustedCallerIdentity | None = None, skill_id: str = DEFAULT_SKILL
    ) -> None:
        if who:
            proposal_scope.reviewer(who)
        with self.sessions.begin() as db:
            facts.write_lock(db, self.cfg)
            skill = authorized(db, skill_id, who, active=True)
            if skill.eval_dir is None:  # Exploration-only Skills have no S8a proof to review.
                return
            s7_reservation.discard_orphans(db, skill_id)
            planned = list(s7.weekly(db, self.s8, week, who, skill))
        for body in planned:
            self._deliver(body, who, automatic=True)
