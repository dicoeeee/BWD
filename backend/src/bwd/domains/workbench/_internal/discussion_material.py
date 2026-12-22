"""Select source rounds and file baselines on the server; check both old and current grants."""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.domains.collector.facade import Collector, DetailFilter
from bwd.domains.kb.facade import KnowledgeBase
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError, ForbiddenError, NotFoundError
from bwd.kernel.models import (
    AttributionCard,
    HealingRound,
    HealingTask,
    ImprovementProposal,
    S8CheckReceipt,
    WorkbenchDiscussion,
    WorkbenchDiscussionTurn,
)
from bwd.kernel.settings import Settings
from bwd.ports.discussion_agent import DiscussionRef
from bwd.ports.kb_git import KbGitPort

from . import facts, patterns, proposal_scope, s7
from .discussion_reviews import current_reviews
from .discussion_types import KbCitation
from .s8_runner import binding
from .skill_scope import authorized, visible_catalog, visible_pattern
from .views import monday, week_of


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass
class Subject:
    skill: str
    kind: str
    key: str
    week: str
    repo: str
    base: str
    title: str = ""
    files: dict[str, str] = field(default_factory=dict)
    refs: dict[str, DiscussionRef] = field(default_factory=dict)
    tasks: dict[str, str] = field(default_factory=dict)
    scopes: set[str] = field(default_factory=set)
    family: list[str] = field(default_factory=list)
    version: str = ""
    origin: tuple[str, str] = ("", "")
    raw_rounds: set[str] = field(default_factory=set)
    review_patterns: set[str] = field(default_factory=set)


class Materials:
    def __init__(self, settings: Settings, git: KbGitPort, kb: KnowledgeBase, collector: Collector):
        self.settings, self.git, self.kb, self.collector = settings, git, kb, collector

    def subject(
        self,
        db: Session,
        who: TrustedCallerIdentity,
        skill: str,
        kind: str,
        key: str,
        week: str | None,
        *,
        write: bool = False,
    ) -> Subject:
        owner = authorized(db, skill, who, active=write)
        if write:
            proposal_scope.reviewer(who)
        ids: dict[str, set[int]] | None = None
        origin = kind, key
        proposal_version: list[str] = []
        family: list[str] = []
        p = None
        if kind == "proposal":
            row = db.get(ImprovementProposal, key)
            if (
                not row
                or row.skill_id != skill
                or not (p := proposal_scope.view(db, self.settings, row, who))
            ):
                raise NotFoundError("Unknown discussion subject")
            if p.pattern_id:
                parent = self.subject(
                    db, who, skill, "pattern", p.pattern_id, week or p.week_key, write=write
                )
                kind, key, family = parent.kind, parent.key, parent.family
                proposal_version.append(parent.version)
            repo, base, paths = p.target_repo, p.base_version, p.target_files
            ids = {c.card_id: set(c.round_numbers) for c in p.evidence_cards}
            week = week or p.week_key
            title = p.title
            proposal_version.extend([p.proposal_id, p.diff_sha256])
            query = (
                select(AttributionCard, HealingTask)
                .join(HealingTask)
                .where(AttributionCard.card_id.in_(ids))
            )
        else:
            ptn = visible_pattern(db, who, key, skill)
            catalog = visible_catalog(db, skill, who)
            root = patterns.survivor(catalog, ptn.pattern_id)
            family = s7.family(catalog, root)
            original = key != root and any(
                self.readable(db, who, skill, turn.context)
                for turn in db.scalars(
                    select(WorkbenchDiscussionTurn)
                    .join(WorkbenchDiscussion)
                    .where(
                        WorkbenchDiscussion.skill_id == skill,
                        WorkbenchDiscussion.subject_kind == "pattern",
                        WorkbenchDiscussion.subject_id == key,
                    )
                )
            )
            key = key if original else root
            title = catalog[key].title
            week = week or next(
                iter(sorted(facts.available_weeks(db, who, skill), reverse=True)),
                week_of(datetime.now(UTC)),
            )
            start = monday(week)
            query = (
                select(AttributionCard, HealingTask)
                .join(HealingTask)
                .where(
                    AttributionCard.pattern_id.in_(family),
                    HealingTask.healing_task_id.in_(
                        facts.task_ids(start, start + patterns.WEEK, who, skill)
                    ),
                )
            )
            repo = owner.git_repo_id
            base = self.git.resolve_commit(repo, owner.verified_ref)
            paths = [owner.skill_dir + "/SKILL.md"]
        material = Subject(skill, kind, key, week, repo, base, title)
        material.origin = origin
        material.family = family
        material.scopes.add(owner.access_scope)
        material.scopes.add(self.settings.s8_repo_scopes.get(repo, "internal-public"))
        # Knowledge document bytes are supplied only by the KB's filtered Agent view.
        if repo not in self.settings.kb_repo_ids:
            tree = self.git.read_tree(repo, base)
            for path in paths:
                scope = proposal_scope.scope(self.settings, repo, path, owner)
                if not who.can_read(scope):
                    raise NotFoundError("Unknown discussion target")
                material.scopes.add(scope)
                if path in tree and len(tree[path].content) <= 48000:
                    try:
                        material.files[path] = tree[path].content.decode()
                    except UnicodeDecodeError:
                        continue
        versions: list[Any] = []
        can_quote_plan = True
        card_ids: list[str] = []
        for card, task in db.execute(query.order_by(AttributionCard.card_id)):
            card_ids.append(card.card_id)
            scope = f"project:{task.product_id}/{task.project_id}"
            if task.skill_id != skill or not who.can_read(scope):
                raise NotFoundError("Unknown discussion evidence")
            material.tasks[task.healing_task_id] = scope
            can_quote_plan &= task.case_source_type == "unqueried"
            rounds = select(HealingRound).where(
                HealingRound.healing_task_id == task.healing_task_id
            )
            if ids is not None:
                rounds = rounds.where(HealingRound.round_no.in_(ids[card.card_id]))
            versions.append(
                [card.card_id, task.healing_task_id, scope, card.root_cause, card.evidence_refs]
            )
            for r in db.scalars(rounds.order_by(HealingRound.round_no)):
                # A report containing human-only case text cannot become a model prompt.
                direct = (
                    task.case_source_type == "unqueried"
                    and not r.case_access_records
                    and not r.report_missing
                )
                sections = r.parsed_report_sections if direct else {}
                can_quote_plan &= not r.case_access_records
                if direct and not sections and r.artifacts_uris.get("report"):
                    archived = self.collector.get_task(
                        who,
                        task.healing_task_id,
                        DetailFilter(round_no=r.round_no, artifact="report"),
                    ).artifact_preview
                    sections = archived.report.sections if archived and archived.report else {}
                description = "外层验证：" + str(r.outer_verify_status or "无回执")
                if not direct and (task.case_source_type != "unqueried" or r.case_access_records):
                    description += "。此轮使用过外部案例，仅提供独立的外层回执。"
                if r.outer_verify_run_id:
                    description += " 验证记录 " + r.outer_verify_run_id
                if sections:
                    material.raw_rounds.add(r.invocation_id)
                    description += "\n" + "\n".join(
                        str(sections[n])[:1200] for n in ("2", "4", "5") if sections.get(n)
                    )
                ref = "round:" + r.invocation_id
                version = digest(
                    [
                        r.invocation_id,
                        r.outer_verify_status,
                        r.outer_verify_run_id,
                        r.artifacts_uris,
                        r.parsed_report_sections,
                        r.case_access_records,
                        description,
                    ]
                )
                material.refs[ref] = DiscussionRef(
                    ref=ref,
                    label=f"{task.healing_task_id} 第 {r.round_no} 轮",
                    version=version,
                    text=description,
                    task_id=task.healing_task_id,
                    round_no=r.round_no,
                )
                versions.append([ref, version])
        reviews = {}
        for reference, original_scope, pattern in current_reviews(
            db, who, skill, card_ids, material.raw_rounds
        ):
            reviews[reference.ref] = reference
            material.scopes.add(original_scope)
            material.review_patterns.add(pattern)
            versions.append([reference.ref, reference.version, reference.text])
        material.refs = {**reviews, **material.refs}
        if p and row and repo not in self.settings.kb_repo_ids:
            meta = row.recommended_eval_tags
            all_sources = len(ids or {}) == len(set(meta.get("evidence_card_ids", [])))
            proof = db.get(S8CheckReceipt, p.s8a_receipt_id) if p.s8a_receipt_id else None
            if (
                all_sources
                and proof
                and proof.stage == "s8a"
                and proof.skill_id == row.skill_id
                and proof.proposal_or_bundle_id == row.proposal_id
                and all(proof.check_summary_json.get(k) == v for k, v in binding(row).items())
                and len(p.git_diff_text) <= 48000
                and p.git_diff_text.strip()
            ):
                ref = "proposal:" + p.proposal_id
                quotation = DiscussionRef(
                    ref=ref,
                    label="当前方案 · " + p.title,
                    version=p.diff_sha256,
                    text=(
                        p.change_rationale + "\n\n" if can_quote_plan and p.change_rationale else ""
                    )
                    + p.git_diff_text,
                    proposal_id=p.proposal_id,
                )
                material.refs = {ref: quotation, **material.refs}
                material.scopes.update(meta.get("rationale_scopes", []))
                versions.append([ref, digest(quotation.text)])
            material.scopes.update(meta.get("file_scopes", []))
            material.scopes.update(meta.get("candidate_scopes", []))
        material.version = digest([skill, kind, key, title, proposal_version, repo, base, versions])
        return material

    def knowledge(
        self, db: Session, who: TrustedCallerIdentity, source: KbCitation
    ) -> DiscussionRef:
        repo, sep, node = source.node_ref.partition(":")
        if not sep or not node:
            raise NotFoundError("Unknown Agent-readable entry")
        item = self.kb.cited_item(
            who, repo, node, source.snapshot_id, product=source.product, project=source.project
        )
        if not item.agent_markdown:
            raise NotFoundError("Unknown Agent-readable entry")
        return DiscussionRef(
            ref="kb:" + source.snapshot_id + ":" + source.node_ref,
            label=item.title,
            version=item.blob_sha,
            text=str(item.agent_markdown)[:4000],
            snapshot_id=source.snapshot_id,
            node_ref=source.node_ref,
        )

    def readable(
        self, db: Session, who: TrustedCallerIdentity, skill: str, context: dict[str, Any]
    ) -> bool:
        if not all(who.can_read(s) for s in context["scopes"]):
            return False
        for task_id, scope in context["tasks"].items():
            task = db.get(HealingTask, task_id)
            if (
                not who.can_read(scope)
                or not task
                or task.skill_id != skill
                or not who.can_read(f"project:{task.product_id}/{task.project_id}")
            ):
                return False
        try:
            owner = authorized(db, skill, who)
            for repo, paths in context.get("targets", [[context["repo"], context["paths"]]]):
                if not who.can_read(self.settings.s8_repo_scopes.get(repo, "internal-public")):
                    return False
                if not all(
                    who.can_read(proposal_scope.scope(self.settings, repo, path, owner))
                    for path in paths
                ):
                    return False
            for ident in context.get("review_patterns", []):
                visible_pattern(db, who, ident, skill)
            for ident in context.get("proposals", []):
                row = db.get(ImprovementProposal, ident)
                if not row or row.skill_id != skill:
                    return False
                p = proposal_scope.view(db, self.settings, row, who)
                if not p or not all(
                    who.can_read(proposal_scope.scope(self.settings, p.target_repo, path, owner))
                    for path in p.target_files
                ):
                    return False
                if p.pattern_id:
                    visible_pattern(db, who, p.pattern_id, skill)
            for ident in context.get("raw_rounds", []):
                r = db.scalar(select(HealingRound).where(HealingRound.invocation_id == ident))
                if (
                    not r
                    or r.case_access_records
                    or (db.get_one(HealingTask, r.healing_task_id).case_source_type != "unqueried")
                ):
                    return False
            for source in context["knowledge"]:
                self.knowledge(db, who, KbCitation.model_validate(source))
        except (ForbiddenError, NotFoundError, ConflictError):
            return False
        return True
