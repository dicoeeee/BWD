"""Trusted repository grants and projections of the exact evidence adopted at creation."""

from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.dtos import RepoFileRef
from bwd.kernel.enums import ProposalStatus, RiskLevel
from bwd.kernel.errors import ForbiddenError, NotFoundError
from bwd.kernel.models import (
    AttributionCard,
    HealingTask,
    ImprovementProposal,
    S8CheckReceipt,
    WorkbenchDiscussionTurn,
)
from bwd.kernel.settings import Settings
from bwd.kernel.skills import DEFAULT_SKILL, SkillView, check_tree_path
from bwd.ports.kb_git import KbGitPort

from . import rework_types, source_grants
from . import s8_checks as sc
from .facts import scoped_tasks
from .proposal_types import Candidate, ConfigFile, EvidenceCard, ProposalView
from .skill_scope import authorized, visible_pattern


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


def scope(settings: Settings, repo: str, path: str, skill: SkillView) -> str:
    RepoFileRef(repo_id=repo, path=path)
    parts = PurePosixPath(path).parts
    if any(p.startswith(".") for p in parts):
        raise ValueError("Invalid target path")
    if repo == skill.git_repo_id:
        if not (
            path.startswith(skill.skill_dir + "/")
            or (skill.eval_dir and path == skill.eval_dir + "/cases.json")
        ):
            raise NotFoundError("Unsupported generic proposal target")
        relative = PurePosixPath(path.removeprefix(skill.skill_dir + "/")).parts
        if len(relative) >= 4 and relative[0] == "projects":
            return f"project:{relative[1]}/{relative[2]}"
    elif repo == skill.enterprise_repo_id:
        if not _enterprise_config(parts):
            raise NotFoundError("Unsupported enterprise proposal target")
        if len(parts) == 4:
            return f"project:{parts[1]}/{parts[2]}"
    elif repo not in settings.kb_repo_ids:
        raise NotFoundError("Unknown proposal repository")
    elif repo != "bwd-kb-shared":
        return settings.s8_repo_scopes.get(repo, "product:" + repo.removeprefix("bwd-kb-"))
    return settings.s8_repo_scopes.get(repo, "internal-public")


def layer(skill: SkillView, repo: str, path: str) -> str:
    name = PurePosixPath(path).name
    layers = {
        sc.PROFILE: "enterprise_profile",
        sc.POLICY: "enterprise_policy",
        sc.OUTPUT: "enterprise_output",
        sc.GUIDE: "case_source_config",
    }
    if repo == skill.git_repo_id:
        return "generic_skill" if skill.enterprise_repo_id else layers.get(name, "generic_skill")
    if repo == skill.enterprise_repo_id:
        return layers.get(name, "case_source_config")
    return "bwd_knowledge"


def reviewer(who: TrustedCallerIdentity) -> None:
    if not who.is_bwd_reviewer:
        raise ForbiddenError("Reviewer required")


def cards(
    db: Session,
    ids: list[str],
    who: TrustedCallerIdentity | None,
    skill_id: str,
    *,
    lock: bool = False,
) -> list[EvidenceCard]:
    query = select(AttributionCard).where(
        AttributionCard.card_id.in_(ids),
        AttributionCard.healing_task_id.in_(scoped_tasks(who, skill_id)),
    )
    if who is not None and lock:
        query = (
            query.join(HealingTask)
            .where(
                HealingTask.product_id.in_(who.allowed_products),
                HealingTask.project_id.in_(who.allowed_projects),
            )
            .with_for_update(read=True, of=HealingTask)
        )
    return [
        EvidenceCard(
            card_id=c.card_id,
            primary_category=c.primary_category,
            attribution_type=c.attribution_type,
            root_cause=c.root_cause,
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
    checked: frozenset[str] = frozenset(),
) -> ProposalView | None:
    skill = authorized(db, row.skill_id, who)
    meta = row.recommended_eval_tags
    returns = return_origins(
        db, settings, who, row.skill_id, meta.get("rework_origins", []), checked
    )
    if returns is None:
        return None
    if meta.get("pending_s7_generation"):
        return None
    if row.proposal_id not in checked and not sources_visible(db, settings, who, row, checked):
        return None
    repo = meta.get("target_repo")
    receipt = db.get(S8CheckReceipt, row.s8a_receipt_id) if row.s8a_receipt_id else None
    if not repo:
        return None
    frozen = meta.get("target_scopes")
    if frozen is not None:
        if not isinstance(frozen, dict) or not all(
            path in frozen and who.can_read(frozen[path]) for path in row.target_files
        ):
            return None
    if frozen is None or write:
        if not write and receipt:
            proof = receipt.verified_baseline_json
            keys = ("git_repo_id", "enterprise_repo_id", "skill_dir", "eval_dir")
            if all(k in proof for k in keys):
                skill = skill.model_copy(update={k: proof[k] for k in keys})
        try:
            grants = [scope(settings, repo, path, skill) for path in row.target_files]
        except (NotFoundError, ValueError):
            return None
        if not all(who.can_read(g) for g in grants):
            return None
    if not who.can_read(settings.s8_repo_scopes.get(repo, "internal-public")):
        return None
    if not all(
        who.can_read(s) for s in [*meta.get("file_scopes", []), *meta.get("candidate_scopes", [])]
    ):
        return None
    ids = meta.get("evidence_card_ids", [])
    visible = cards(db, ids, who, skill.skill_id, lock=write)
    if ids and (not visible or (write and len(visible) != len(ids))):
        return None
    rationale_scopes = meta.get("rationale_scopes")
    readable_rationale = (
        len(visible) == len(ids)
        and isinstance(rationale_scopes, list)
        and bool(rationale_scopes) == bool(ids)
        and all(
            isinstance(s, str) and s.startswith("project:") and who.can_read(s)
            for s in rationale_scopes
        )
    )
    source = (
        db.get(WorkbenchDiscussionTurn, meta["current_draft_turn"])
        if meta.get("current_draft_turn")
        else None
    )
    origin = None
    if source and source.result:
        from .revision_types import DraftOrigin

        used = set(source.result.get("citations", []))
        origin = DraftOrigin.model_validate(
            dict(
                turn_id=source.turn_id,
                question=source.text,
                answer=source.result["answer"],
                constraints=source.context.get("constraints", []),
                citations=[ref for ref in source.context["refs"] if ref["ref"] in used],
            )
        )
    return ProposalView(
        latest_return=returns[-1] if returns else None,
        draft_origin=origin,
        historical_rationale=bool(meta.get("draft_source_turns")),
        revision=meta.get("revision", 0),
        skill_id=row.skill_id,
        proposal_id=row.proposal_id,
        pattern_id=row.pattern_id,
        week_key=row.week_key,
        status=ProposalStatus(row.status),
        title=row.title,
        change_rationale=meta.get("change_rationale") if readable_rationale else None,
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
        blocking_error=receipt.blocking_error
        if receipt and receipt.skill_id == row.skill_id
        else None,
        spec_review_items=row.spec_review_items or [],
        reviewer_note=row.reviewer_note,
    )


def configs(
    settings: Settings, git: KbGitPort, who: TrustedCallerIdentity, skill: SkillView
) -> list[ConfigFile]:
    result = []
    generic = git.resolve_commit(skill.git_repo_id, skill.verified_ref)
    pins = [(skill.git_repo_id, generic)]
    if enterprise := skill.enterprise_repo_id:
        pins.append(
            (
                enterprise,
                git.verified_enterprise_commit(
                    skill.git_repo_id,
                    generic,
                    enterprise,
                    skill.verified_enterprise_ref or "refs/bwd/seed",
                    skill_id=skill.skill_id,
                    skill_dir=skill.skill_dir,
                ),
            )
        )
    for repo, pin in pins:
        for name, blob in sorted(git.read_tree(repo, pin).items()):
            if repo == skill.git_repo_id:
                if not name.startswith(skill.skill_dir + "/"):
                    continue
                relative = name.removeprefix(skill.skill_dir + "/")
                if not (
                    relative == "SKILL.md"
                    or relative.startswith("references/")
                    or (
                        not skill.enterprise_repo_id
                        and _enterprise_config(PurePosixPath(relative).parts)
                    )
                ):
                    continue
            elif not _enterprise_config(PurePosixPath(name).parts):
                continue
            if who.can_read(scope(settings, repo, name, skill)):
                try:
                    content = blob.content.decode()
                except UnicodeDecodeError:
                    continue
                result.append(
                    ConfigFile(target_repo=repo, path=name, base_version=pin, content=content)
                )
    return result


def _check_historical_bundle(r: S8CheckReceipt, settings: Settings, git: KbGitPort) -> None:
    """11a only published layered bundles, with this pre-registry baseline proof."""
    baseline = r.verified_baseline_json
    repo = settings.s8_generic_repo
    summary = r.check_summary_json
    if (
        r.skill_id != DEFAULT_SKILL
        or baseline.keys()
        != {
            "verified_skill_commit",
            "verified_eval_commit",
            "verified_enterprise_commit",
            "sealed_evidence_ref",
            "sealed_evidence_sha256",
            "runtime_config",
            "allowed_skips",
            "generic_skill_sha256",
            "eval_tree_sha256",
            "spec_sha256",
        }
        or not baseline["verified_enterprise_commit"]
        or r.proposal_or_bundle_id != r.receipt_id
        or summary["candidate_repo"] != repo
        or summary["candidate_tag"] != "candidate-" + r.receipt_id
    ):
        raise ValueError("Not a verified 11a layered candidate")
    with git.open_worktree(repo, summary["candidate_commit"]) as tree:
        skill_dir = "skills/" + DEFAULT_SKILL
        for path in (skill_dir, "bundle"):
            check_tree_path(tree, path)
        if (
            compute_tree_digest(tree / skill_dir) != r.generic_skill_sha256
            or compute_tree_digest(tree / "bundle", packaged=True) != r.enterprise_bundle_sha256
        ):
            raise ValueError("Historical candidate digests differ from the tagged checkout")


def checked_candidate(
    r: S8CheckReceipt, skill: SkillView, settings: Settings, git: KbGitPort
) -> Candidate | None:
    historical = "package_root" not in r.check_summary_json
    item = candidate(r, package_root="bundle" if historical else None)
    if not historical:
        proof = r.verified_baseline_json
        root = "bundle" if proof["enterprise_repo_id"] else proof["skill_dir"]
        if item.package_root != root or item.candidate_repo != proof["git_repo_id"]:
            return None
    if (
        not item.proposal_ids
        or not all(m.confirmed for m in item.policy_migrations)
        or len({m.sample_id for m in item.policy_migrations}) != len(item.policy_migrations)
        or git.resolve_commit(item.candidate_repo, "refs/tags/" + item.candidate_tag)
        != item.candidate_commit
    ):
        return None
    if historical:
        _check_historical_bundle(r, settings, git)
    return item


def candidate(r: S8CheckReceipt, *, package_root: str | None = None) -> Candidate:
    s = r.check_summary_json
    return Candidate.model_validate(
        dict(
            package_root=package_root if package_root is not None else s["package_root"],
            skill_id=r.skill_id,
            receipt_id=r.receipt_id,
            returned_for_rework=r.returned_for_rework_json is not None,
            candidate_tag=s["candidate_tag"],
            candidate_repo=s["candidate_repo"],
            candidate_commit=s["candidate_commit"],
            generic_skill_sha256=r.generic_skill_sha256,
            enterprise_bundle_sha256=r.enterprise_bundle_sha256,
            candidate_snapshot_id=s["candidate_snapshot_id"],
            proposal_ids=s["proposal_ids"],
            proposal_revisions=s.get("proposal_revisions", []),
            recommended_eval_tags=s["rules"],
            policy_migrations=s["policy_migrations"],
        )
    )


def require_view(
    db: Session,
    settings: Settings,
    row: ImprovementProposal,
    who: TrustedCallerIdentity,
    *,
    write: bool = False,
) -> ProposalView:
    projected = view(db, settings, row, who, write=write)
    if projected is None:
        raise NotFoundError("Unknown proposal")
    return projected


def context_visible(
    db: Session,
    settings: Settings,
    who: TrustedCallerIdentity,
    skill: str,
    context: dict[str, Any],
    checked: frozenset[str] = frozenset(),
) -> bool:
    owner = authorized(db, skill, who)

    def targets(repo: str, paths: list[str]) -> bool:
        return who.can_read(settings.s8_repo_scopes.get(repo, "internal-public")) and all(
            who.can_read(scope(settings, repo, path, owner)) for path in paths
        )

    def proposal(key: str) -> bool:
        row = db.get(ImprovementProposal, key)
        if not row or row.skill_id != skill:
            return False
        p = view(db, settings, row, who, checked=checked)
        if not p or not targets(p.target_repo, p.target_files):
            return False
        if p.pattern_id:
            visible_pattern(db, who, p.pattern_id, skill)
        return True

    return source_grants.readable(db, who, skill, context, targets, proposal)


def sources_visible(
    db: Session,
    settings: Settings,
    who: TrustedCallerIdentity,
    row: ImprovementProposal,
    checked: frozenset[str] = frozenset(),
) -> bool:
    for key in row.recommended_eval_tags.get("draft_source_turns", []):
        turn = db.get(WorkbenchDiscussionTurn, key)
        if not turn or not context_visible(
            db, settings, who, row.skill_id, turn.context, checked | {row.proposal_id}
        ):
            return False
    return True


def return_origins(
    db: Session,
    settings: Settings,
    who: TrustedCallerIdentity,
    skill: str,
    ids: list[str],
    checked: frozenset[str] = frozenset(),
) -> list[rework_types.ReturnRecord] | None:
    return rework_types.origins(
        db,
        ids,
        who,
        checked,
        lambda guard, seen: context_visible(db, settings, who, skill, guard, seen),
    )
