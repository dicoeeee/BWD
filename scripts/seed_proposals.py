"""Use the ordinary generate/check/review/merge paths for the local S8 examples."""

import difflib
import json

from sqlalchemy import Connection, Engine, select
from sqlalchemy.orm import Session

from bwd.apps.bootstrap import build_auth, build_proposals
from bwd.domains.workbench.facade import Candidate, ManualProposal, Review
from bwd.kernel.models import AttributionCard, ImprovementProposal, S8CheckReceipt
from bwd.kernel.settings import Settings


def seed_proposals(settings: Settings, conn: Connection, engine: Engine, reset: bool) -> Candidate:
    who = build_auth(settings.model_copy(update={"auth_adapter": "mock_header"})).resolve_caller(
        {"x-bwd-user": "reviewer"}
    )
    service = build_proposals(settings, engine=engine, connection=conn)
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
            "demo-11-candidate",
            "按已验证版本筛选案例",
            settings.s8_enterprise_repo,
            "case-source.md",
            "demo-alpha",
        ),
    ]
    with Session(conn) as db, db.begin():
        for key, title, repo, path, task in examples:
            existing = db.get(ImprovementProposal, key)
            if existing and (not reset or key == "demo-11-candidate"):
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
        previous = db.scalar(
            select(S8CheckReceipt.receipt_id)
            .where(
                S8CheckReceipt.stage == "s8b",
                S8CheckReceipt.blocking_error.is_(None),
                S8CheckReceipt.check_summary_json.contains(
                    {"passed": True, "proposal_ids": ["demo-11-candidate"]}
                ),
            )
            .order_by(S8CheckReceipt.created_at)
        )
        if previous:
            return service.lookup(who, previous)
    proposal = next(p for p in service.listing(who) if p.proposal_id == "demo-11-candidate")
    if proposal.status != "approved":
        service.review(
            who,
            proposal.proposal_id,
            Review(
                action="approve",
                expected_diff_sha256=proposal.diff_sha256,
                expected_s8a_receipt_id=proposal.s8a_receipt_id,
            ),
        )
    return service.verify(who, (proposal.proposal_id,))
