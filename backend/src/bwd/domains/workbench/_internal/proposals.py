"""S7 reservation and reviewer decisions serialized with the analysis/release writer."""

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import Connection, Engine, select
from sqlalchemy.orm import Session, sessionmaker

from bwd.domains.kb.facade import file_access_scopes
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import AttributionCard, ImprovementProposal, ProblemPattern, S8CheckReceipt
from bwd.kernel.skills import DEFAULT_SKILL
from bwd.ports.agent_runtime import AgentRuntimePort

from . import facts, lifecycle, patterns, policy_migrations, proposal_scope, s7, s8_offline
from . import s8_checks as sc
from .proposal_types import Candidate, ConfigFile, ManualProposal, ProposalView, Review
from .s8_runner import S8Runner, binding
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
        repo, files = body.target_repo, list(body.target_files)
        grants = [proposal_scope.scope(self.cfg, repo, p) for p in files]
        if who and not all(who.can_read(g) for g in grants):
            raise NotFoundError("Unknown target repository or project")
        ids = list(dict.fromkeys(body.evidence_card_ids))
        related_patterns: list[str] = []
        pattern = None
        if body.pattern_id:
            pattern = db.get(ProblemPattern, body.pattern_id)
            if pattern and pattern.skill_id != DEFAULT_SKILL:
                raise ConflictError("Pattern belongs to a different Skill")
            if not pattern or pattern.merged_into_pattern_id:
                raise NotFoundError("Unknown active pattern")
            library = patterns.library(db)
            related_patterns = s7.family(library, body.pattern_id)
            related = set(
                db.scalars(
                    select(AttributionCard.card_id).where(
                        AttributionCard.healing_task_id.in_(facts.default_tasks()),
                        AttributionCard.pattern_id.in_(related_patterns),
                    )
                )
            )
            if who and not ids:
                ids = [c.card_id for c in proposal_scope.cards(db, sorted(related), who)]
            if who and (not ids or not set(ids) <= related):
                raise NotFoundError("No visible evidence for this pattern")
        if len(proposal_scope.cards(db, ids, who, lock=True)) != len(ids):
            raise NotFoundError("Unknown source evidence")
        week = body.week_key or week_of(datetime.now(UTC))
        if pattern and pattern.status in lifecycle.OBSERVATION:
            raise ConflictError("Pattern is in release observation")
        if related_patterns and s7.occupied(db, related_patterns, week, manual=who is not None):
            raise ConflictError("Pattern already has a proposal")
        layers = {
            sc.PROFILE: "enterprise_profile",
            sc.POLICY: "enterprise_policy",
            sc.OUTPUT: "enterprise_output",
            sc.GUIDE: "case_source_config",
        }
        layer = (
            "generic_skill"
            if repo == self.cfg.s8_generic_repo
            else (
                layers.get(Path(files[0]).name, "case_source_config")
                if repo == self.cfg.s8_enterprise_repo
                else "bwd_knowledge"
            )
        )
        base = self.s8.git.resolve_commit(repo, body.base_version)
        file_scopes = []
        if repo in self.s8.kb.repo_ids:
            file_scopes = file_access_scopes(self.s8.git.read_tree(repo, base), files)
            if who and not all(who.can_read(s) for s in file_scopes):
                raise NotFoundError("Unknown source file")
        row = ImprovementProposal(
            skill_id=DEFAULT_SKILL,
            proposal_id=key or "prop-" + uuid4().hex,
            week_key=week,
            pattern_id=body.pattern_id,
            title=body.revision_reason or f"Review {repo}/{files[0]}",
            improvement_layer=layer,
            status="draft",
            risk_level="medium",
            target_files=files,
            git_diff_text=body.git_diff_text or "",
            recommended_eval_tags=dict(
                target_repo=repo,
                base_version=base,
                file_scopes=file_scopes,
                evidence_card_ids=ids,
                rules=[r.model_dump(mode="json") for r in body.recommended_eval_tags],
            ),
        )
        db.add(row)
        db.flush()  # Reserve before the agent's first external effect, under WORKBENCH_LOCK.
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
            facts.write_lock(db)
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
        if row.skill_id != DEFAULT_SKILL:
            raise ConflictError("Proposal belongs to a different Skill")
        view = proposal_scope.view(db, self.cfg, row, who, write=write)
        if view is None:
            raise NotFoundError("Unknown proposal")
        return view

    def listing(self, who: TrustedCallerIdentity, week: str | None = None) -> list[ProposalView]:
        with self.sessions() as db:
            query = (
                select(ImprovementProposal)
                .where(ImprovementProposal.skill_id == DEFAULT_SKILL)
                .order_by(ImprovementProposal.created_at.desc())
            )
            if week:
                query = query.where(ImprovementProposal.week_key == week)
            return [
                v for p in db.scalars(query) if (v := proposal_scope.view(db, self.cfg, p, who))
            ]

    def generate(self, week: str, who: TrustedCallerIdentity | None = None) -> None:
        if who:
            proposal_scope.reviewer(who)
        with self.sessions.begin() as db:
            facts.write_lock(db)
            for body in s7.weekly(db, self.s8, week, who):
                self._submit(db, body, who)

    def review(self, who: TrustedCallerIdentity, key: str, body: Review) -> ProposalView:
        proposal_scope.reviewer(who)
        with self.sessions.begin() as db:
            facts.write_lock(db)
            row = db.get(ImprovementProposal, key, with_for_update=True)
            if row is None:
                raise NotFoundError("Unknown proposal")
            previous = self._visible(db, row, who, write=True)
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
                    self._checked_receipt(db, row)
                    policy_migrations.confirm(
                        row, body.confirmed_migration_ids, self.s8.samples, body.migration_versions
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
    def _checked_receipt(db: Session, row: ImprovementProposal) -> None:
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

    def verify(self, who: TrustedCallerIdentity, ids: tuple[str, ...]) -> Candidate:
        proposal_scope.reviewer(who)
        with self.sessions.begin() as db:
            facts.write_lock(db)
            self.s8.require_suite(db)
            rows = []
            for key in sorted(set(ids)):
                p = db.get(ImprovementProposal, key, with_for_update=True)
                if p is None:
                    raise NotFoundError("Unknown proposal")
                self._visible(db, p, who, write=True)
                if (
                    p.status != "approved"
                    or p.recommended_eval_tags.get("approved_s8a_receipt_id") != p.s8a_receipt_id
                ):
                    raise ConflictError("S8b requires currently approved content")
                self._checked_receipt(db, p)
                rows.append(p)
            if len(rows) != len(ids) or not rows:
                raise ConflictError("Select distinct approved proposals")
            r = self.s8.run(db, rows, merged=True)
            if not r.blocking_error:
                for p in rows:
                    p.status = "s8b_verified"
                    lifecycle.reflect_status(db, p)
                return candidate(r)
            error = r.blocking_error
        raise ConflictError("Merged S8b check failed: " + error)

    def receipts(self, who: TrustedCallerIdentity) -> list[Candidate]:
        with self.sessions() as db:
            rows = db.scalars(
                select(S8CheckReceipt)
                .where(
                    S8CheckReceipt.skill_id == DEFAULT_SKILL,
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
        if not r or r.skill_id != DEFAULT_SKILL or r.stage != "s8b" or not s8_offline.full_pass(r):
            return None
        try:
            item = candidate(r)
            if (
                not item.proposal_ids
                or not all(m.confirmed for m in item.policy_migrations)
                or len({m.sample_id for m in item.policy_migrations}) != len(item.policy_migrations)
                or item.candidate_repo != self.cfg.s8_generic_repo
                or self.s8.git.resolve_commit(
                    item.candidate_repo, "refs/tags/" + item.candidate_tag
                )
                != item.candidate_commit
            ):
                return None
        except (ValueError, KeyError, NotFoundError):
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
        self, who: TrustedCallerIdentity, receipt_id: str | None, *, require_suite: bool = False
    ) -> Candidate:
        with self.sessions() as db:
            r = db.get(S8CheckReceipt, receipt_id) if receipt_id else None
            item = self._candidate(db, r, who)
            if not item:
                raise ConflictError("A passed S8b receipt for this candidate is required")
            if require_suite:
                self.s8.require_suite(db)
            return item

    def configs(self, who: TrustedCallerIdentity) -> list[ConfigFile]:
        return proposal_scope.configs(self.cfg, self.s8.git, who)


def candidate(r: S8CheckReceipt) -> Candidate:
    s = r.check_summary_json
    return Candidate.model_validate(
        dict(
            skill_id=r.skill_id,
            receipt_id=r.receipt_id,
            candidate_tag=s["candidate_tag"],
            candidate_repo=s["candidate_repo"],
            candidate_commit=s["candidate_commit"],
            generic_skill_sha256=r.generic_skill_sha256,
            enterprise_bundle_sha256=r.enterprise_bundle_sha256,
            candidate_snapshot_id=s["candidate_snapshot_id"],
            proposal_ids=s["proposal_ids"],
            recommended_eval_tags=s["rules"],
            policy_migrations=s["policy_migrations"],
        )
    )
