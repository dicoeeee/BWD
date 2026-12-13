"""Use the ordinary generate/check/review/merge paths for the local S8 examples."""

import difflib
import json

from seed_ownership import LEGACY_PROPOSAL, claim, collision, owned, require_owner
from sqlalchemy import Connection, Engine, select
from sqlalchemy.orm import Session

from bwd.apps.bootstrap import build_auth, build_proposals
from bwd.domains.workbench.facade import Candidate, ManualProposal, Proposals, Review
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError
from bwd.kernel.models import (
    AttributionCard,
    EvalBatchManifest,
    ImprovementProposal,
    S8CheckReceipt,
)
from bwd.kernel.settings import Settings
from bwd.kernel.skills import DEFAULT_SKILL

LEGACY_TITLES = {
    "demo-11-spec": "复核入口对工具链的诊断要求",
    "demo-11-profile": "调整工具链失败的默认处置方式",
    "demo-11-guide": "补充案例查询的工具链条件",
    "demo-11-candidate": "按已验证版本筛选案例",
}


def preflight_proposals(conn: Connection, *, multi: bool) -> None:
    with Session(conn) as db:
        for key, title in LEGACY_TITLES.items():
            row = db.get(ImprovementProposal, key, with_for_update=True)
            if not row or owned(conn, "proposal", key, row.created_at):
                continue
            # A pre-claim seed wrote its proposal and matching S8a in the same transaction.
            proof = db.get(S8CheckReceipt, row.s8a_receipt_id) if row.s8a_receipt_id else None
            if not (
                proof
                and proof.stage == "s8a"
                and proof.proposal_or_bundle_id == key
                and proof.created_at == row.created_at
                and row.skill_id == proof.skill_id == DEFAULT_SKILL
                and row.title == title
                and row.week_key == "2026-W48"
                and row.recommended_eval_tags.get("evidence_card_ids")
            ):
                raise collision(key)
            if multi:
                claim(conn, "proposal", key, row.created_at)


def reviewer(settings: Settings) -> TrustedCallerIdentity:
    return build_auth(settings.model_copy(update={"auth_adapter": "mock_header"})).resolve_caller(
        {"x-bwd-user": "reviewer"}
    )


def _passed_receipt(db: Session, skill_id: str, key: str) -> S8CheckReceipt | None:
    return db.scalar(
        select(S8CheckReceipt)
        .where(
            S8CheckReceipt.skill_id == skill_id,
            S8CheckReceipt.stage == "s8b",
            S8CheckReceipt.blocking_error.is_(None),
            S8CheckReceipt.check_summary_json.has_key("package_root"),
            S8CheckReceipt.check_summary_json.contains({"passed": True, "proposal_ids": [key]}),
        )
        .order_by(S8CheckReceipt.created_at)
    )


def preflight_draft(
    conn: Connection, skill_id: str, proposal_id: str, batch_id: str, sample_id: str
) -> None:
    """Reject pre-approval recordings before any seed ownership claims or fixture writes."""
    with Session(conn) as db:
        proposal = db.get(ImprovementProposal, proposal_id)
        receipt = _passed_receipt(db, skill_id, proposal_id)
        batch = db.get(EvalBatchManifest, batch_id)
        if not (proposal or receipt or batch):
            return
        if proposal:
            require_owner(conn, "proposal", proposal_id, proposal.created_at)
        if batch:
            require_owner(conn, "batch", batch_id, batch.s8b_receipt_id or "")

        error = "检测到不兼容旧草稿演示数据，请使用干净演示库重新初始化"
        if not proposal or not receipt or proposal.skill_id != skill_id:
            raise ConflictError(error)
        migrations = receipt.check_summary_json.get("policy_migrations")
        if (
            not migrations
            or len(migrations) != 1
            or migrations != proposal.recommended_eval_tags.get("policy_migrations")
            or migrations[0].get("sample_id") != sample_id
            or migrations[0].get("confirmed") is not True
        ):
            raise ConflictError(error)
        # Receipt publication commits separately. An interrupted first freeze can resume.
        if batch:
            pairs = [s for s in batch.frozen_samples if s.get("is_policy_migrated")]
            if (
                batch.s8b_receipt_id != receipt.receipt_id
                or len(pairs) != 1
                or any(
                    pairs[0].get(k) != migrations[0].get(k)
                    for k in ("sample_id", "baseline_sample_version", "candidate_sample_version")
                )
            ):
                raise ConflictError(error)


def demo_candidate(
    conn: Connection,
    service: Proposals,
    who: TrustedCallerIdentity,
    key: str,
    skill_id: str = DEFAULT_SKILL,
    *,
    migrations: tuple[str, ...] = (),
) -> Candidate:
    with Session(conn) as db:
        previous = _passed_receipt(db, skill_id, key)
    if previous:
        return service.lookup(who, previous.receipt_id)
    proposal = next(p for p in service.listing(who, skill_id=skill_id) if p.proposal_id == key)
    if proposal.status != "approved":
        service.review(
            who,
            key,
            Review(
                skill_id=skill_id,
                action="approve",
                confirmed_migration_ids=migrations,
                expected_diff_sha256=proposal.diff_sha256,
                expected_s8a_receipt_id=proposal.s8a_receipt_id,
            ),
        )
    return service.verify(who, (key,), skill_id=skill_id)


def seed_proposals(settings: Settings, conn: Connection, engine: Engine, reset: bool) -> Candidate:
    who = reviewer(settings)
    service = build_proposals(settings, engine=engine, connection=conn)
    candidate_id = "demo-11-candidate"
    with Session(conn) as db:
        old = db.scalar(
            select(S8CheckReceipt.receipt_id)
            .where(
                S8CheckReceipt.stage == "s8b",
                S8CheckReceipt.check_summary_json.contains(
                    {"passed": True, "proposal_ids": [candidate_id]}
                ),
                ~S8CheckReceipt.check_summary_json.has_key("package_root"),
            )
            .limit(1)
        )
        if old is not None:
            # Build a new baseline through S8 for a pre-11b demo. Keep its old recording.
            candidate_id = LEGACY_PROPOSAL
    examples = [
        (
            "demo-11-spec",
            "复核入口对工具链的诊断要求",
            settings.s8_generic_repo,
            "skills/ci-self-healing/SKILL.md",
            "demo-alpha",
        ),
        (
            "demo-11-profile",
            "调整工具链失败的默认处置方式",
            settings.s8_enterprise_repo,
            "classification-profile.json",
            "demo-beta",
        ),
        (
            "demo-11-guide",
            "补充案例查询的工具链条件",
            settings.s8_enterprise_repo,
            "case-source.md",
            "demo-gamma",
        ),
        (
            candidate_id,
            "按已验证版本筛选案例",
            settings.s8_enterprise_repo,
            "case-source.md",
            "demo-alpha",
        ),
    ]
    with Session(conn) as db, db.begin():
        for key, title, repo, path, task in examples:
            existing = db.get(ImprovementProposal, key)
            if existing and (settings.seed_profile == "multi" or key == LEGACY_PROPOSAL):
                require_owner(conn, "proposal", key, existing.created_at)
            if existing and (not reset or key == candidate_id):
                continue
            if existing:
                db.delete(existing)
                db.flush()
            pin = service.s8.git.resolve_commit(repo, "refs/bwd/seed")
            old = service.s8.git.read_tree(repo, pin)[path].content.decode()
            if key == "demo-11-spec":
                new = old.replace("确认", "核对")
            elif key == "demo-11-profile":
                profile = json.loads(old)
                profile["categories"][1].update(
                    expected_disposition="must_fix", expected_route="standard_flow"
                )
                new = json.dumps(profile, ensure_ascii=False, indent=2) + "\n"
            else:
                new = old + "\n" + title + "。\n"
            patch = "".join(
                difflib.unified_diff(
                    old.splitlines(True), new.splitlines(True), "a/" + path, "b/" + path
                )
            )
            evidence = db.scalars(
                select(AttributionCard.card_id).filter_by(healing_task_id=task)
            ).all()
            body = ManualProposal(
                target_repo=repo,
                target_files=(path,),
                base_version=pin,
                week_key="2026-W48",
                revision_reason=title,
                git_diff_text=patch,
                evidence_card_ids=tuple(evidence),
            )
            service.submit(who, body, proposal_id=key)
            if settings.seed_profile == "multi" or key == LEGACY_PROPOSAL:
                claim(conn, "proposal", key, db.get_one(ImprovementProposal, key).created_at)
    return demo_candidate(conn, service, who, candidate_id)
