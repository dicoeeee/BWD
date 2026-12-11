"""Weekly S7 selection and the inputs sent to the isolated Diff generator."""

import json
from collections import Counter
from collections.abc import Iterator

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.domains.kb.facade import file_access_scopes
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.models import AttributionCard, ImprovementProposal, ProblemPattern
from bwd.kernel.skills import DEFAULT_SKILL
from bwd.ports.eval_service import SampleTagRule

from . import facts, patterns, proposal_scope
from . import s8_checks as sc
from .lifecycle import OBSERVATION
from .proposal_types import ManualProposal
from .s8_runner import S8Runner
from .views import monday


def family(library: dict[str, ProblemPattern], target: str) -> list[str]:
    return [key for key in library if patterns.survivor(library, key) == target]


def occupied(db: Session, related: list[str], week: str, *, manual: bool) -> bool:
    p = ImprovementProposal
    # A released row still participates in the physical same-week partial unique index.
    same_week = (p.week_key == week) & (p.status != "rejected" if manual else True)
    return bool(
        db.scalar(
            select(
                select(p.proposal_id)
                .where(
                    p.skill_id == DEFAULT_SKILL,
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
        {
            "card_id": card.card_id,
            "root_cause": card.root_cause,
            "correct_approach": card.correct_approach,
            "target": card.improvement_target,
        }
        for card in db.scalars(
            select(AttributionCard)
            .where(
                AttributionCard.card_id.in_(ids),
                AttributionCard.healing_task_id.in_(facts.default_tasks()),
            )
            .order_by(AttributionCard.card_id)
        )
    ]
    return json.dumps(
        {
            "task": "workbench_git_diff",
            "reason": row.title,
            "layer": row.improvement_layer,
            "allowed_paths": row.target_files,
            "evidence": evidence,
        },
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
    db: Session, s8: S8Runner, week: str, who: TrustedCallerIdentity | None
) -> Iterator[ManualProposal]:
    end = monday(week) + patterns.WEEK
    rows = facts.load(db, facts.task_ids(end - patterns.WINDOW, end, who))
    library = patterns.library(db)
    groups = patterns.grouped(library, rows)
    for pattern in patterns.top(library, rows, end, exclude_statuses=OBSERVATION):
        if occupied(db, family(library, pattern.pattern_id), week, manual=False):
            continue
        members = groups[pattern.pattern_id]
        layer = pattern.improvement_layer
        repo, ref = s8.config.s8_enterprise_repo, s8.config.s8_verified_ref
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
            repo, ref = s8.config.s8_generic_repo, s8.config.s8_verified_ref
            files = s8.git.read_tree(repo, s8.git.resolve_commit(repo, ref))
            paths = sorted(p for p in files if p.startswith(sc.SKILL + "/"))
            verification = sc.SKILL + "/references/verification.md"
            path = cited_file(members, paths) or (
                verification if verification in files else sc.ENTRY
            )
        else:
            ref = s8.enterprise_pin(s8.git.resolve_commit(s8.config.s8_generic_repo, ref))
            path = {
                "enterprise_profile": sc.PROFILE,
                "enterprise_policy": sc.POLICY,
                "enterprise_output": sc.OUTPUT,
                "case_source_config": sc.GUIDE,
            }[layer]
        if who and not who.can_read(proposal_scope.scope(s8.config, repo, path)):
            continue
        yield ManualProposal(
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
