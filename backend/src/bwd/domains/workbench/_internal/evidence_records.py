"""Pinned task evidence, visible decision history and original report projections."""

import hashlib
import json
from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.enums import EvidenceVerdict
from bwd.kernel.models import AttributionCard, HealingTask, PatternEvidenceReview, ProblemPattern

from . import facts, patterns
from .evidence_types import (
    ArchivedEvidence,
    EvidenceHistory,
    EvidenceRecord,
    EvidenceRound,
    TaskEvidence,
)


def _rounds(f: facts.Facts) -> list[EvidenceRound]:
    return [
        EvidenceRound(
            round_no=r.round_no,
            invocation_id=r.invocation_id,
            sections=r.parsed_report_sections or {},
            artifacts=r.artifacts_uris,
            outer_status=r.outer_verify_status,
            outer_run=r.outer_verify_run_id,
        )
        for r in f.rounds
    ]


def _source(key: str, title: str, f: facts.Facts, rounds: list[EvidenceRound]) -> str:
    assert f.card
    content = [
        key,
        title,
        f.card.pattern_id,
        f.card.root_cause,
        f.card.evidence_refs,
        f.task.product_id,
        f.task.project_id,
        f.task.skill_id,
        f.task.skill_version,
        f.task.bwd_snapshot_id,
        [r.model_dump() for r in rounds],
    ]
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def history(
    db: Session, ids: list[str], who: TrustedCallerIdentity, catalog: dict[str, ProblemPattern]
) -> dict[tuple[str, str], list[PatternEvidenceReview]]:
    result: dict[tuple[str, str], list[PatternEvidenceReview]] = defaultdict(list)
    if ids:
        for r in db.scalars(
            select(PatternEvidenceReview)
            .where(PatternEvidenceReview.card_id.in_(ids))
            .order_by(PatternEvidenceReview.revision.desc())
        ):
            if r.pattern_id in catalog and who.can_read(r.archive["scope"]):
                result[(r.card_id, patterns.survivor(catalog, r.pattern_id))].append(r)
    return result


def record(r: PatternEvidenceReview) -> EvidenceRecord:
    return EvidenceRecord(
        revision=r.revision,
        pattern_id=r.pattern_id,
        verdict=EvidenceVerdict(r.verdict),
        reviewed_by=r.reviewed_by,
        note=r.note,
        source_version=r.source_version,
        created_at=r.created_at,
        judgement=r.archive["judgement"],
        round=EvidenceRound.model_validate(r.archive["round"]),
    )


def entry(
    key: str, title: str, f: facts.Facts, records: list[PatternEvidenceReview]
) -> TaskEvidence:
    assert f.card
    rounds = _rounds(f)
    version = _source(key, title, f, rounds)
    history = [record(r) for r in records]
    current = history[0] if history and history[0].source_version == version else None
    return TaskEvidence(
        card_id=f.card.card_id,
        task_id=f.key,
        root_cause=f.card.root_cause,
        source_version=version,
        revision=history[0].revision if history else 0,
        verdict=current.verdict if current else EvidenceVerdict.PENDING,
        rounds=rounds,
        history=history,
    )


def archive_page(
    db: Session,
    who: TrustedCallerIdentity,
    skill: str,
    root: str,
    family: list[str],
    week: str | None,
    offset: int,
    limit: int,
) -> EvidenceHistory:
    stored = PatternEvidenceReview
    query = (
        select(stored, HealingTask.healing_task_id)
        .join(AttributionCard, AttributionCard.card_id == stored.card_id)
        .join(HealingTask, HealingTask.healing_task_id == AttributionCard.healing_task_id)
        .where(
            stored.pattern_id.in_(family),
            HealingTask.healing_task_id.in_(facts.scoped_tasks(who, skill)),
        )
        .order_by(stored.created_at.desc(), stored.card_id, stored.revision.desc())
    )
    if week:
        task_week = func.to_char(func.timezone("UTC", HealingTask.task_started_at), 'IYYY-"W"IW')
        query = query.where(func.coalesce(stored.archive["week_key"].astext, task_week) == week)
    total = 0
    items = []
    for decision, task_id in db.execute(query).yield_per(100):
        if not who.can_read(decision.archive["scope"]):
            continue
        if offset <= total < offset + limit:
            items.append(
                ArchivedEvidence(
                    **record(decision).model_dump(), card_id=decision.card_id, task_id=task_id
                )
            )
        total += 1
    return EvidenceHistory(
        skill_id=skill, pattern_id=root, week_key=week, total=total, offset=offset, items=items
    )
