"""S7 reservation and reviewer decisions serialized with the analysis/release writer."""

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
    S8CheckReceipt,
)
from bwd.kernel.skills import DEFAULT_SKILL
from bwd.ports.agent_runtime import AgentRuntimePort

from . import facts, lifecycle, patterns, policy_migrations, proposal_scope, s7, s8_offline
from .proposal_types import Candidate, ConfigFile, ManualProposal, ProposalView, Review
from .s8_runner import S8Runner, binding
from .skill_scope import authorized, visible_pattern
from .views import week_of


class Proposals:
    def __init__(self, engine: Engine | Connection, agent: AgentRuntimePort, runner: S8Runner):
        self.sessions = sessionmaker(bind=engine, expire_on_commit=False)
        self.agent, self.s8, self.cfg = agent, runner, runner.config

    def _submit(
        self,
        db: Session,
        body: ManualProposal,
        who: TrustedCallerIdentity | None,
        *,
        key: str | None = None,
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
        db.add(row)
        db.flush()  # Reserve before the first external effect, under WORKBENCH_LOCK.
        if body.git_diff_text is None:
            with self.s8.git.open_worktree(repo, base) as tree:
                generated = self.agent.generate_git_diff(tree, s7.prompt(db, row), files)
            row.git_diff_text = generated.diff_text
            if generated.modified_files:
                if not set(generated.modified_files) <= set(files):
                    raise ConflictError("Generated Diff escaped its target")
                row.target_files = list(generated.modified_files)
        self._check(db, row)
        return row

    def _check(self, db: Session, row: ImprovementProposal) -> None:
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
        with self.sessions.begin() as db:
            facts.write_lock(db, self.cfg)
            row = self._submit(db, body, who, key=proposal_id)
            return self._visible(db, row, who)

    def _visible(
        self,
        db: Session,
        row: ImprovementProposal,
        who: TrustedCallerIdentity,
        *,
        write: bool = False,
    ) -> ProposalView:
        view = proposal_scope.view(db, self.cfg, row, who, write=write)
        if view is None:
            raise NotFoundError("Unknown proposal")
        return view

    def listing(
        self, who: TrustedCallerIdentity, week: str | None = None, skill_id: str = DEFAULT_SKILL
    ) -> list[ProposalView]:
        with self.sessions() as db:
            authorized(db, skill_id, who)
            query = (
                select(ImprovementProposal)
                .where(ImprovementProposal.skill_id == skill_id)
                .order_by(ImprovementProposal.created_at.desc())
            )
            if week:
                query = query.where(ImprovementProposal.week_key == week)
            return [
                v for p in db.scalars(query) if (v := proposal_scope.view(db, self.cfg, p, who))
            ]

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
            for body in s7.weekly(db, self.s8, week, who, skill):
                self._submit(db, body, who)

    def review(self, who: TrustedCallerIdentity, key: str, body: Review) -> ProposalView:
        proposal_scope.reviewer(who)
        with self.sessions.begin() as db:
            facts.write_lock(db, self.cfg)
            row = db.get(ImprovementProposal, key, with_for_update=True)
            if row is None:
                raise NotFoundError("Unknown proposal")
            authorized(db, row.skill_id, who, active=body.action != "reject")
            previous = self._visible(db, row, who, write=body.action != "reject")
            if "skill_id" in body.model_fields_set and body.skill_id != row.skill_id:
                raise ConflictError("Proposal belongs to another Skill")
            if row.status in ("released", "s8b_verified", "rejected") or (
                body.expected_diff_sha256,
                body.expected_s8a_receipt_id,
            ) != (previous.diff_sha256, row.s8a_receipt_id):
                raise ConflictError("Review no longer matches the current Diff and S8a receipt")
            if row.status == "s8a_blocked" and body.action == "approve":
                raise ConflictError("Edit the blocked proposal and pass S8a before approving")
            row.reviewer_note = body.reviewer_note
            if body.action == "reject":
                row.status = "rejected"
                lifecycle.reflect_status(db, row)
            else:
                if body.git_diff_text is not None:
                    row.git_diff_text = body.git_diff_text
                    row.spec_review_items = None
                    self._check(db, row)
                if body.action == "approve" and row.status == "NEEDS_SPEC_REVIEW":
                    items = row.spec_review_items or []
                    if not items or set(body.confirmed_clause_ids) != {
                        i["behavior_id"] for i in items
                    }:
                        raise ConflictError("Confirm all impacted specification clauses")
                    row.spec_review_items = [i | {"confirmed_by": who.user_id} for i in items]
                    self._check(db, row)
                if body.action == "approve" and row.status == "pending_review":
                    self.check_receipt(db, row)
                    policy_migrations.confirm(
                        db,
                        row,
                        body.confirmed_migration_ids,
                        self.s8.samples,
                        body.migration_versions,
                    )
                    row.recommended_eval_tags = row.recommended_eval_tags | {
                        "approved_s8a_receipt_id": row.s8a_receipt_id
                    }
                    row.status = "approved"
                    lifecycle.reflect_status(db, row)
            if body.action == "approve" and row.status != "approved":
                raise ConflictError("Approval requires a passed S8a receipt")
            return self._visible(db, row, who)

    @staticmethod
    def check_receipt(db: Session, row: ImprovementProposal) -> None:
        r = db.get(S8CheckReceipt, row.s8a_receipt_id) if row.s8a_receipt_id else None
        if (
            r is None
            or r.skill_id != row.skill_id
            or r.stage != "s8a"
            or r.proposal_or_bundle_id != row.proposal_id
            or r.blocking_error
            or not r.check_summary_json.get("passed")
            or not s8_offline.approval_proof(db, r)
            or any(r.check_summary_json.get(k) != v for k, v in binding(row).items())
        ):
            raise ConflictError("Current content differs from the passed S8a receipt")

    def verify(
        self, who: TrustedCallerIdentity, ids: tuple[str, ...], skill_id: str | None = None
    ) -> Candidate:
        proposal_scope.reviewer(who)
        with self.sessions.begin() as db:
            facts.write_lock(db, self.cfg)
            if skill_id is not None:
                authorized(db, skill_id, who)
                self.s8.require_suite(db, skill_id)
            if len(set(ids)) != len(ids) or not ids:
                raise ConflictError("Select distinct approved proposals")
            rows = []
            for key in sorted(ids):
                p = db.get(ImprovementProposal, key, with_for_update=True)
                if p is None:
                    raise NotFoundError("Unknown proposal")
                authorized(db, p.skill_id, who, active=True)
                self._visible(db, p, who, write=True)
                rows.append(p)
            if {p.skill_id for p in rows} != {skill_id or rows[0].skill_id}:
                raise ConflictError("S8b cannot mix Skills")
            if skill_id is None:
                self.s8.require_suite(db, rows[0].skill_id)
            for p in rows:
                if (
                    p.status != "approved"
                    or p.recommended_eval_tags.get("approved_s8a_receipt_id") != p.s8a_receipt_id
                ):
                    raise ConflictError("S8b requires currently approved content")
                self.check_receipt(db, p)
            r = self.s8.run(db, rows, merged=True)
            if not r.blocking_error:
                for p in rows:
                    p.status = "s8b_verified"
                    lifecycle.reflect_status(db, p)
                return proposal_scope.candidate(r)
            error = r.blocking_error
        raise ConflictError("Merged S8b check failed: " + error)

    def receipts(
        self, who: TrustedCallerIdentity, skill_id: str = DEFAULT_SKILL
    ) -> list[Candidate]:
        with self.sessions() as db:
            authorized(db, skill_id, who)
            rows = db.scalars(
                select(S8CheckReceipt)
                .where(
                    S8CheckReceipt.skill_id == skill_id,
                    S8CheckReceipt.stage == "s8b",
                    S8CheckReceipt.blocking_error.is_(None),
                    S8CheckReceipt.check_summary_json.contains({"passed": True}),
                )
                .order_by(S8CheckReceipt.created_at.desc())
            )
            return [item for r in rows if (item := self._candidate(db, r, who))]

    def _candidate(
        self, db: Session, r: S8CheckReceipt | None, who: TrustedCallerIdentity
    ) -> Candidate | None:
        if not r or r.stage != "s8b" or not s8_offline.full_pass(r):
            return None
        skill = authorized(db, r.skill_id, who)
        try:
            item = proposal_scope.checked_candidate(r, skill, self.cfg, self.s8.git)
            if item is None:
                return None
        except (OSError, ValueError, KeyError, NotFoundError):
            return None
        for key in item.proposal_ids:
            row = db.get(ImprovementProposal, key)
            if (
                not row
                or row.skill_id != r.skill_id
                or not proposal_scope.view(db, self.cfg, row, who)
            ):
                return None
        return item

    def lookup(
        self,
        who: TrustedCallerIdentity,
        receipt_id: str | None,
        *,
        admission: Session | None = None,
        historical_only: bool = False,
    ) -> Candidate:
        with nullcontext(admission) if admission is not None else self.sessions() as db:
            r = db.get(S8CheckReceipt, receipt_id) if receipt_id else None
            if historical_only and r and "package_root" in r.check_summary_json:
                raise ConflictError("Historical trial requires an 11a S8b receipt")
            item = self._candidate(db, r, who)
            if not item:
                raise ConflictError("A passed S8b receipt for this candidate is required")
            if admission is not None and r:
                skill = self.s8.require_suite(db, item.skill_id)
                mode = self.cfg.adapter_modes["skill_harness"]
                s8_offline.require_current(r, skill, self.s8.git, mode)
            return item

    def configs(
        self, who: TrustedCallerIdentity, skill_id: str = DEFAULT_SKILL
    ) -> list[ConfigFile]:
        with self.sessions() as db:
            return proposal_scope.configs(self.cfg, self.s8.git, who, authorized(db, skill_id, who))
