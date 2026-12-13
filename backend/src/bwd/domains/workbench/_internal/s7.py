"""Weekly S7 selection and the inputs sent to the isolated Diff generator."""

import json
from collections import Counter
from collections.abc import Iterator

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.domains.kb.facade import file_access_scopes
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.models import AttributionCard, ImprovementProposal, ProblemPattern
from bwd.kernel.skills import DEFAULT_SKILL, SkillView
from bwd.ports.eval_service import SampleTagRule

from . import facts, patterns, proposal_scope
from . import s8_checks as sc
from .lifecycle import OBSERVATION
from .proposal_types import ManualProposal
from .s8_runner import S8Runner
from .views import monday


def family(library: dict[str, ProblemPattern], target: str) -> list[str]:
    return [key for key in library if patterns.survivor(library, key) == target]


def occupied(
    db: Session, related: list[str], week: str, *, manual: bool, skill_id: str = DEFAULT_SKILL
) -> bool:
    p = ImprovementProposal
    same_week = (p.week_key == week) & (p.status != "rejected" if manual else True)
    return bool(
        db.scalar(
            select(
                select(p.proposal_id)
                .where(
                    p.skill_id == skill_id,
                    p.pattern_id.in_(related),
                    (p.status.not_in(("released", "rejected"))) | same_week,
                )
                .exists()
            )
        )
    )


def prompt(db: Session, row: ImprovementProposal) -> str:
    ids = row.recommended_eval_tags["evidence_card_ids"]
    evidence = [
        dict(
            card_id=card.card_id,
            root_cause=card.root_cause,
            correct_approach=card.correct_approach,
            target=card.improvement_target,
        )
        for card in db.scalars(
            select(AttributionCard)
            .where(
                AttributionCard.card_id.in_(ids),
                AttributionCard.healing_task_id.in_(facts.scoped_tasks(skill_id=row.skill_id)),
            )
            .order_by(AttributionCard.card_id)
        )
    ]
    return json.dumps(
        dict(
            task="workbench_git_diff",
            reason=row.title,
            layer=row.improvement_layer,
            allowed_paths=row.target_files,
            evidence=evidence,
        ),
        ensure_ascii=False,
    )


def cited_file(members: list[facts.Facts], paths: list[str]) -> str | None:
    votes: Counter[str] = Counter()
    for member in members:
        if member.card is None:
            continue
        location = (
            str(member.card.improvement_target.get("location", "")).partition("#")[0].strip(" `")
        )
        if not location:
            continue
        matches = [p for p in paths if p == location or p.endswith("/" + location)]
        if len(matches) == 1:
            votes[matches[0]] += 1
    return min(votes, key=lambda p: (-votes[p], p)) if votes else None


def weekly(
    db: Session, s8: S8Runner, week: str, who: TrustedCallerIdentity | None, skill: SkillView
) -> Iterator[ManualProposal]:
    end = monday(week) + patterns.WEEK
    rows = facts.load(db, facts.task_ids(end - patterns.WINDOW, end, who, skill.skill_id))
    library = patterns.library(db, skill.skill_id)
    groups = patterns.grouped(library, rows)
    for pattern in patterns.top(library, rows, end, exclude_statuses=OBSERVATION):
        if occupied(
            db, family(library, pattern.pattern_id), week, manual=False, skill_id=pattern.skill_id
        ):
            continue
        members = groups[pattern.pattern_id]
        layer = pattern.improvement_layer
        repo, ref = skill.git_repo_id, skill.verified_ref
        if layer == "bwd_knowledge":
            products = {f.task.product_id for f in members}
            repo = "bwd-kb-" + (next(iter(products)) if len(products) == 1 else "shared")
            if repo not in s8.kb.repo_ids:
                repo = "bwd-kb-shared"
            _, pins = s8.kb_pins(db)
            ref = pins[repo]
            files = s8.git.read_tree(repo, ref)
            paths = sorted(
                p
                for p in files
                if p.startswith(("knowledge/", "cases/", "pitfalls/")) and p.endswith(".md")
            )
            if who:
                paths = [
                    p for p in paths if all(who.can_read(s) for s in file_access_scopes(files, [p]))
                ]
            guides = [p for p in paths if p.startswith("knowledge/")]
            matching = [p for p in guides if "/" + pattern.primary_category + "/" in p]
            if not paths:
                continue
            path = cited_file(members, paths) or (matching or guides or paths)[0]
        elif layer == "generic_skill":
            files = s8.git.read_tree(repo, s8.git.resolve_commit(repo, ref))
            paths = sorted(p for p in files if p.startswith(skill.skill_dir + "/"))
            verification = skill.skill_dir + "/references/verification.md"
            path = cited_file(members, paths) or (
                verification if verification in files else skill.skill_dir + "/SKILL.md"
            )
        else:
            path = {
                "enterprise_profile": sc.PROFILE,
                "enterprise_policy": sc.POLICY,
                "enterprise_output": sc.OUTPUT,
                "case_source_config": sc.GUIDE,
            }[layer]
            if skill.enterprise_repo_id:
                repo = skill.enterprise_repo_id
                ref = s8.enterprise_pin(s8.git.resolve_commit(skill.git_repo_id, ref), skill)
            else:
                path = skill.skill_dir + "/" + path
                if path not in s8.git.read_tree(repo, s8.git.resolve_commit(repo, ref)):
                    continue
        if who and not who.can_read(proposal_scope.scope(s8.config, repo, path, skill)):
            continue
        yield ManualProposal(
            skill_id=pattern.skill_id,
            target_repo=repo,
            target_files=(path,),
            base_version=ref,
            revision_reason=pattern.title,
            week_key=week,
            pattern_id=pattern.pattern_id,
            evidence_card_ids=tuple(f.card.card_id for f in members if f.card),
            recommended_eval_tags=(
                SampleTagRule(filters={"eval_category_code": pattern.primary_category}),
            ),
        )
