"""Read through the authorized task. Artifact selectors are names, never storage URIs."""

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ForbiddenError, NotFoundError
from bwd.kernel.models.collector import (
    HealingRound,
    HealingTask,
    MrBackfillEvent,
    RoundAttempt,
    RoundClassification,
)
from bwd.kernel.models.workbench import AttributionCard
from bwd.ports.storage import ObjectStoragePort

from .report import parse_report
from .views import (
    ArchivedReport,
    ArtifactPreview,
    AttemptView,
    AttributionView,
    ClassificationView,
    DetailFilter,
    MrBackfillView,
    RoundView,
    ScopeFilter,
    TaskDetail,
    TaskFilter,
    TaskPage,
    TaskView,
    classification_categories,
)

_PREVIEW_BYTES = 16 * 1024
UNKNOWN_CATEGORY = "分类待定"
# Match Python str.strip() on archived categories, including non-ASCII separators.
_WHITESPACE = (
    " \t\n\r\v\f\x1c\x1d\x1e\x1f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004"
    "\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
)


def resolved_primary_category() -> ColumnElement[str]:
    """One category per HealingTask for both weekly reporting and audit drilldown."""
    label = func.btrim(RoundClassification.primary_category, _WHITESPACE)
    first = (
        select(label)
        .where(
            RoundClassification.healing_task_id == HealingTask.healing_task_id,
            label.not_in(("", UNKNOWN_CATEGORY)),
        )
        .order_by(RoundClassification.round_no.desc(), RoundClassification.failure_object_idx)
        .limit(1)
        .correlate(HealingTask)
        .scalar_subquery()
    )
    return func.coalesce(first, UNKNOWN_CATEGORY)


def _scope(caller: TrustedCallerIdentity, query: ScopeFilter) -> Select[HealingTask]:
    products = caller.allowed_products
    projects = caller.allowed_projects
    if (
        not products
        or not projects
        or (query.product_id is not None and query.product_id not in products)
        or (query.project_id is not None and query.project_id not in projects)
    ):
        raise ForbiddenError("Task scope is not permitted")
    return select(HealingTask).where(
        HealingTask.product_id.in_(
            [query.product_id] if query.product_id is not None else products
        ),
        HealingTask.project_id.in_(
            [query.project_id] if query.project_id is not None else projects
        ),
    )


def list_tasks(db: Session, caller: TrustedCallerIdentity, query: TaskFilter) -> TaskPage:
    stmt = _scope(caller, query)
    if query.skill_id is not None:
        stmt = stmt.where(HealingTask.skill_id == query.skill_id)
    if query.entry_scenario is not None:
        stmt = stmt.where(HealingTask.entry_scenario == query.entry_scenario)
    if query.release_id is not None:
        stmt = stmt.where(HealingTask.release_id == query.release_id)
    if query.case_source_type is not None:
        stmt = stmt.where(HealingTask.case_source_type == query.case_source_type.value)
    if query.outer_final_status is not None:
        stmt = stmt.where(HealingTask.outer_final_status == query.outer_final_status.value)
    if query.signal_tag is not None:
        stmt = stmt.where(HealingTask.signal_tags.contains([query.signal_tag]))
    if query.primary_category is not None:
        stmt = stmt.where(resolved_primary_category() == query.primary_category)
    if query.start:
        stmt = stmt.where(HealingTask.task_started_at >= query.start)
    if query.end:
        stmt = stmt.where(HealingTask.task_started_at <= query.end)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    ordered = stmt.order_by(HealingTask.task_started_at.desc(), HealingTask.healing_task_id)
    rows = db.scalars(ordered.limit(query.limit).offset(query.offset))
    return TaskPage(
        items=[TaskView.model_validate(row) for row in rows],
        total=total,
        limit=query.limit,
        offset=query.offset,
    )


def _preview(
    detail: TaskDetail, query: DetailFilter, storage: ObjectStoragePort
) -> ArtifactPreview | None:
    name = query.artifact
    if name is None:
        return None
    uri = None
    invocation = None
    if query.round_no is not None:
        for row in detail.rounds:
            if row.round_no == query.round_no:
                uri = row.artifacts_uris.get(name)
                invocation = row.invocation_id
                break
    elif name == "candidate_diff":
        uri = detail.task.candidate_diff_uri
    elif name == "human_net_diff" and detail.mr_backfill:
        uri = detail.mr_backfill.human_net_diff_uri
    if not uri:
        raise NotFoundError("Artifact not found")
    content = storage.get_bytes(uri)
    archived = None
    if name == "report" and invocation and len(content) <= _PREVIEW_BYTES:
        parsed = parse_report(content)
        if parsed.invocation_id == invocation:
            archived = ArchivedReport(
                sections=parsed.sections,
                primary_categories=sorted({c.primary_category for c in parsed.classifications}),
                all_categories=sorted(
                    {cat for c in parsed.classifications for cat in c.all_categories}
                ),
            )
    return ArtifactPreview(
        uri=uri,
        text=content[:_PREVIEW_BYTES].decode("utf-8", errors="replace"),
        truncated=len(content) > _PREVIEW_BYTES,
        report=archived,
    )


def get_task(
    db: Session,
    caller: TrustedCallerIdentity,
    key: str,
    query: DetailFilter,
    storage: ObjectStoragePort,
) -> TaskDetail:
    task = db.scalar(_scope(caller, query).where(HealingTask.healing_task_id == key))
    if task is None:
        raise NotFoundError("Task not found")
    rounds = select(HealingRound).filter_by(healing_task_id=key).order_by(HealingRound.round_no)
    attempts = (
        select(RoundAttempt)
        .join(HealingRound)
        .where(HealingRound.healing_task_id == key)
        .order_by(HealingRound.round_no, RoundAttempt.attempt_idx)
    )
    classifications = (
        select(RoundClassification)
        .filter_by(healing_task_id=key)
        .order_by(RoundClassification.round_no, RoundClassification.failure_object_idx)
    )
    mr = db.get(MrBackfillEvent, key)
    card = db.scalar(select(AttributionCard).filter_by(healing_task_id=key))
    detail = TaskDetail(
        task=TaskView.model_validate(task),
        rounds=[RoundView.model_validate(row) for row in db.scalars(rounds)],
        attempts=[AttemptView.model_validate(row) for row in db.scalars(attempts)],
        classifications=[ClassificationView.model_validate(r) for r in db.scalars(classifications)],
        mr_backfill=MrBackfillView.model_validate(mr) if mr else None,
        attribution_card=AttributionView.model_validate(card) if card else None,
        artifact_preview=None,
    )
    if detail.attribution_card is not None:
        detail.attribution_card.all_categories = classification_categories(detail.classifications)
    detail.artifact_preview = _preview(detail, query, storage)
    return detail
