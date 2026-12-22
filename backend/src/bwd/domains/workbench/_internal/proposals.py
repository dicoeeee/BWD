"""S7 reservation and reviewer decisions serialized with the analysis/release writer."""

from contextlib import nullcontext

from sqlalchemy import Connection, Engine, select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import (
    ImprovementProposal,
    S8CheckReceipt,
)
from bwd.kernel.skills import DEFAULT_SKILL
from bwd.ports.agent_runtime import AgentRuntimePort
from bwd.ports.auth import AuthIdentityPort

from . import (
    facts,
    lifecycle,
    policy_migrations,
    proposal_scope,
    s8_offline,
)
from .discussions import Discussions
from .proposal_types import Candidate, ConfigFile, ManualProposal, ProposalView, Review
from .s7_submission import S7Submission
from .s8_runner import S8Runner, binding
from .skill_scope import authorized


class Proposals:
    def __init__(
        self,
        engine: Engine | Connection,
        agent: AgentRuntimePort,
        runner: S8Runner,
        identities: AuthIdentityPort | None = None,
        discussions: Discussions | None = None,
    ):
        self.submissions = S7Submission(engine, agent, runner, identities, discussions)
        self.sessions, self.s8, self.cfg = self.submissions.sessions, runner, runner.config

    def submit(
        self, who: TrustedCallerIdentity, body: ManualProposal, *, proposal_id: str | None = None
    ) -> ProposalView:
        return self.submissions.submit(who, body, proposal_id=proposal_id)

    def generate(
        self, week: str, who: TrustedCallerIdentity | None = None, skill_id: str = DEFAULT_SKILL
    ) -> None:
        self.submissions.generate(week, who, skill_id)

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

    def review(self, who: TrustedCallerIdentity, key: str, body: Review) -> ProposalView:
        proposal_scope.reviewer(who)
        with self.sessions.begin() as db:
            facts.write_lock(db, self.cfg)
            row = db.get(ImprovementProposal, key, with_for_update=True)
            if row is None:
                raise NotFoundError("Unknown proposal")
            authorized(db, row.skill_id, who, active=body.action != "reject")
            previous = proposal_scope.require_view(
                db, self.cfg, row, who, write=body.action != "reject"
            )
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
                    self.submissions.check(db, row)
                if body.action == "approve" and row.status == "NEEDS_SPEC_REVIEW":
                    items = row.spec_review_items or []
                    if not items or set(body.confirmed_clause_ids) != {
                        i["behavior_id"] for i in items
                    }:
                        raise ConflictError("Confirm all impacted specification clauses")
                    row.spec_review_items = [i | {"confirmed_by": who.user_id} for i in items]
                    self.submissions.check(db, row)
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
            return proposal_scope.require_view(db, self.cfg, row, who)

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
                proposal_scope.require_view(db, self.cfg, p, who, write=True)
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
