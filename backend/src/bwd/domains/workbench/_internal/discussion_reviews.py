"""Project the current human verdict using the same source revision as the problem page."""

from collections.abc import Iterator

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.models import AttributionCard, PatternEvidenceReview
from bwd.ports.discussion_agent import DiscussionRef

from . import evidence_records, facts, patterns
from .skill_scope import visible_catalog


def current_reviews(
    db: Session, who: TrustedCallerIdentity, skill: str, cards: list[str], raw_rounds: set[str]
) -> Iterator[tuple[DiscussionRef, str, str]]:
    reviewed = set(
        db.scalars(
            select(PatternEvidenceReview.card_id).where(PatternEvidenceReview.card_id.in_(cards))
        )
    )
    if not reviewed:
        return
    catalog = visible_catalog(db, skill, who)
    recent = evidence_records.history(db, sorted(reviewed), who, catalog)
    query = select(AttributionCard.healing_task_id).where(AttributionCard.card_id.in_(reviewed))
    for f in facts.load(db, query):
        if not f.card or f.card.pattern_id not in catalog:
            continue
        root = patterns.survivor(catalog, f.card.pattern_id)
        reports = recent.get((f.card.card_id, root), [])
        if not reports:
            continue
        entry = evidence_records.entry(root, catalog[root].title, f, reports)
        decision = entry.history[0]
        if decision.source_version != entry.source_version:
            continue
        verdict = {"supports": "支持", "refutes": "反驳", "pending": "待查"}[decision.verdict]
        summary = "人工核实结论：" + verdict
        if decision.round.invocation_id in raw_rounds:
            summary += "。核实理由：" + decision.note
        yield (
            DiscussionRef(
                ref=f"judgement:{f.card.card_id}:{decision.revision}",
                label=f"{f.key} 第 {decision.round.round_no} 轮 · 人工核实",
                version=f"{entry.source_version}/{decision.revision}",
                text=summary,
                task_id=f.key,
                round_no=decision.round.round_no,
                pattern_id=root,
                card_id=f.card.card_id,
            ),
            reports[0].archive["scope"],
            reports[0].pattern_id,
        )
