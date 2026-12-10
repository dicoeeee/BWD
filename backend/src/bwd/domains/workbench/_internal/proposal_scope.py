"""Trusted repository grants and projections of the exact evidence adopted at creation."""

from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.domains.collector.facade import visible_task_ids
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.dtos import RepoFileRef
from bwd.kernel.enums import ProposalStatus, RiskLevel
from bwd.kernel.errors import ForbiddenError, NotFoundError
from bwd.kernel.models import AttributionCard, HealingTask, ImprovementProposal, S8CheckReceipt
from bwd.kernel.settings import Settings
from bwd.ports.kb_git import KbGitPort

from . import s8_checks as sc
from .proposal_types import ConfigFile, EvidenceCard, ProposalView


def _enterprise_config(parts: tuple[str, ...]) -> bool:
    return bool(
        parts
        and parts[-1] in sc.CONFIGS
        and (
            len(parts) == 1
            or (
                len(parts) == 4
                and parts[0] == "projects"
                and not any(p.startswith(".") for p in parts)
            )
        )
    )


def scope(settings: Settings, repo: str, path: str) -> str:
    RepoFileRef(repo_id=repo, path=path)
    parts = PurePosixPath(path).parts
    if any(p.startswith(".") for p in parts):
        raise ValueError("Invalid target path")
    if repo == settings.s8_generic_repo:
        if not (path.startswith(sc.SKILL + "/") or path == sc.CASES):
            raise NotFoundError("Unsupported generic proposal target")
    elif repo == settings.s8_enterprise_repo:
        if not _enterprise_config(parts):
            raise NotFoundError("Unsupported enterprise proposal target")
        if len(parts) == 4:
            return f"project:{parts[1]}/{parts[2]}"
    elif repo not in settings.kb_repo_ids:
        raise NotFoundError("Unknown proposal repository")
    elif repo != "bwd-kb-shared":
        return settings.s8_repo_scopes.get(repo, "product:" + repo.removeprefix("bwd-kb-"))
    return settings.s8_repo_scopes.get(repo, "internal-public")


def reviewer(who: TrustedCallerIdentity) -> None:
    if not who.is_bwd_reviewer:
        raise ForbiddenError("Reviewer required")


def cards(
    db: Session, ids: list[str], who: TrustedCallerIdentity | None, *, lock: bool = False
) -> list[EvidenceCard]:
    query = select(AttributionCard).where(AttributionCard.card_id.in_(ids))
    if who is not None and lock:
        query = (
            query.join(HealingTask)
            .where(
                HealingTask.product_id.in_(who.allowed_products),
                HealingTask.project_id.in_(who.allowed_projects),
            )
            .with_for_update(read=True, of=HealingTask)
        )
    elif who is not None:
        query = query.where(AttributionCard.healing_task_id.in_(visible_task_ids(who)))
    return [
        EvidenceCard(
            card_id=c.card_id,
            healing_task_id=c.healing_task_id,
            round_numbers=sorted(
                {i["round_no"] for i in c.evidence_refs if i.get("round_no") is not None}
            ),
            evidence_kinds=sorted({i["kind"] for i in c.evidence_refs}),
        )
        for c in db.scalars(query.order_by(AttributionCard.card_id))
    ]


def view(
    db: Session,
    settings: Settings,
    row: ImprovementProposal,
    who: TrustedCallerIdentity,
    *,
    write: bool = False,
) -> ProposalView | None:
    meta = row.recommended_eval_tags
    repo = meta.get("target_repo")
    if not repo or not all(who.can_read(scope(settings, repo, p)) for p in row.target_files):
        return None
    if not all(
        who.can_read(s) for s in [*meta.get("file_scopes", []), *meta.get("candidate_scopes", [])]
    ):
        return None
    ids = meta.get("evidence_card_ids", [])
    visible = cards(db, ids, who, lock=write)
    if ids and (not visible or (write and len(visible) != len(ids))):
        return None
    receipt = db.get(S8CheckReceipt, row.s8a_receipt_id) if row.s8a_receipt_id else None
    return ProposalView(
        proposal_id=row.proposal_id,
        pattern_id=row.pattern_id,
        week_key=row.week_key,
        status=ProposalStatus(row.status),
        title=row.title,
        improvement_layer=row.improvement_layer,
        target_repo=repo,
        base_version=meta["base_version"],
        target_files=row.target_files,
        git_diff_text=row.git_diff_text,
        diff_sha256=sc.sha(row.git_diff_text.encode()),
        risk_level=RiskLevel(row.risk_level),
        recommended_eval_tags=meta.get("rules", []),
        evidence_cards=visible,
        modifies_profile_disposition=row.modifies_profile_disposition,
        affected_eval_sample_ids=row.affected_eval_sample_ids,
        policy_migrations=meta.get("policy_migrations", []),
        s8a_receipt_id=row.s8a_receipt_id,
        blocking_error=receipt.blocking_error if receipt else None,
        spec_review_items=row.spec_review_items or [],
        reviewer_note=row.reviewer_note,
    )


def configs(settings: Settings, git: KbGitPort, who: TrustedCallerIdentity) -> list[ConfigFile]:
    result = []
    generic = git.resolve_commit(settings.s8_generic_repo, settings.s8_verified_ref)
    enterprise = git.verified_enterprise_commit(
        settings.s8_generic_repo,
        generic,
        settings.s8_enterprise_repo,
        settings.s8_verified_enterprise_ref,
    )
    for repo, pin in [
        (settings.s8_generic_repo, generic),
        (settings.s8_enterprise_repo, enterprise),
    ]:
        for name, blob in sorted(git.read_tree(repo, pin).items()):
            if repo == settings.s8_generic_repo:
                if name != sc.ENTRY and not name.startswith(sc.SKILL + "/references/"):
                    continue
            elif not _enterprise_config(PurePosixPath(name).parts):
                continue
            if who.can_read(scope(settings, repo, name)):
                try:
                    content = blob.content.decode()
                except UnicodeDecodeError:
                    continue
                result.append(
                    ConfigFile(
                        target_repo=repo,
                        path=name,
                        base_version=pin,
                        content=content,
                    )
                )
    return result
