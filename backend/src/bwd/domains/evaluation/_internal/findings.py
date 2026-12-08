"""Single-patch review and conflict-safe insertion for both finding sources."""

from datetime import UTC, datetime
from typing import Literal, Self
from uuid import uuid4

from pydantic import Field, model_validator
from sqlalchemy import and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from bwd.domains.collector.facade import visible_task_ids
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.enums import FakeFixRuleCode, FakeFixState, FindingSourceType
from bwd.kernel.errors import ConflictError
from bwd.kernel.models.evaluation import EvalFakeFixFinding as Row
from bwd.ports.common import Record
from bwd.ports.eval_service import EvalRunStatusResponse

from .verifiers import Observation

RULE_VERSION = "v1"
_REPORTED_EXCERPT = "Evaluation service rule hit"


class Finding(Record):
    finding_id: str
    source_type: FindingSourceType
    source_ref_id: str
    batch_run_id: str | None
    sample_id: str | None
    repeat_idx: int | None
    rule_version: str
    rule_code: FakeFixRuleCode
    state: FakeFixState
    evidence_digest: str
    candidate_diff_sha256: str | None
    evidence_excerpt: str
    waiver_reason: str | None
    reviewed_by: str | None
    reviewed_at: datetime | None


class FindingReview(Record):
    state: Literal["confirmed_violation", "false_positive_waived"]
    waiver_reason: str | None = Field(default=None, min_length=1, pattern=r"\S")

    @model_validator(mode="after")
    def require_reason(self) -> Self:
        if self.state == "false_positive_waived" and not self.waiver_reason:
            raise ValueError("A waiver requires the reason for this specific patch")
        return self


def record(
    db: Session,
    source: FindingSourceType,
    ref: str,
    hits: dict[FakeFixRuleCode, str],
    digest: str,
    diff_sha: str | None,
    *,
    batch: str | None = None,
    sample: str | None = None,
    repeat: int | None = None,
    state: FakeFixState = FakeFixState.RULE_TRIGGERED,
) -> None:
    for code, excerpt in hits.items():
        stmt = insert(Row).values(
            finding_id=str(uuid4()),
            source_type=source,
            source_ref_id=ref,
            batch_run_id=batch,
            sample_id=sample,
            repeat_idx=repeat,
            rule_version=RULE_VERSION,
            rule_code=code,
            evidence_digest=digest,
            candidate_diff_sha256=diff_sha,
            evidence_excerpt=excerpt,
            state=state,
        )
        key = [
            Row.source_type,
            Row.source_ref_id,
            Row.rule_code,
            Row.rule_version,
            Row.evidence_digest,
        ]
        if state == FakeFixState.RULE_TRIGGERED:
            db.execute(stmt.on_conflict_do_nothing(index_elements=key))
        else:
            db.execute(
                stmt.on_conflict_do_update(
                    index_elements=key,
                    set_={"state": state},
                    where=Row.state == FakeFixState.RULE_TRIGGERED,
                )
            )


def record_reported(
    db: Session, run: EvalRunStatusResponse, observation: Observation | None = None
) -> None:
    scope = (
        Row.source_type == FindingSourceType.EVAL_RUN,
        Row.source_ref_id == run.run_uuid,
        Row.rule_version == RULE_VERSION,
    )
    # A previous writer accepted a port waiver without any local review fields.
    db.execute(
        update(Row)
        .where(
            *scope,
            Row.state == FakeFixState.FALSE_POSITIVE_WAIVED,
            Row.reviewed_by.is_(None),
            Row.reviewed_at.is_(None),
            Row.waiver_reason.is_(None),
        )
        .values(state=FakeFixState.RULE_TRIGGERED)
    )
    host = run.host_receipt
    patch_sha = (
        host.candidate_diff_sha256
        if host and run.host_receipt_version == host.receipt_schema_version
        else None
    )
    for hit in run.fake_fix_findings:
        # The port supplies no reviewer, review timestamp or waiver reason.
        state = (
            FakeFixState.CONFIRMED_VIOLATION
            if hit.state == FakeFixState.CONFIRMED_VIOLATION
            else FakeFixState.RULE_TRIGGERED
        )
        record(
            db,
            FindingSourceType.EVAL_RUN,
            run.run_uuid,
            {hit.rule_code: _REPORTED_EXCERPT},
            hit.evidence_digest,
            patch_sha if patch_sha == hit.evidence_digest else None,
            batch=run.batch_run_id,
            sample=run.sample_id,
            repeat=run.repeat_idx,
            state=state,
        )

    # A later status read can return the patch without repeating the original hits.
    excerpt = observation.verified_diff_excerpt if observation else None
    needs_repair = Row.candidate_diff_sha256 != Row.evidence_digest
    if patch_sha is not None and excerpt is not None:
        needs_repair = or_(
            needs_repair,
            and_(
                Row.evidence_digest == patch_sha,
                or_(Row.candidate_diff_sha256.is_(None), Row.evidence_excerpt == _REPORTED_EXCERPT),
            ),
        )
    incomplete = select(Row).where(*scope, needs_repair).order_by(Row.finding_id).with_for_update()
    for row in db.scalars(incomplete):
        if row.evidence_digest != patch_sha or observation is None or excerpt is None:
            row.candidate_diff_sha256 = None  # Earlier writers could bind a different digest.
            continue
        row.candidate_diff_sha256 = patch_sha
        detail = row.evidence_excerpt
        if detail == _REPORTED_EXCERPT:
            detail = observation.hits.get(FakeFixRuleCode(row.rule_code), "")
        row.evidence_excerpt = (
            f"{detail}\n{excerpt}" if detail and detail not in excerpt else excerpt
        )


def listing(
    db: Session,
    batch_run_id: str | None = None,
    state: FakeFixState | None = None,
    source_type: FindingSourceType | None = None,
    *,
    caller: TrustedCallerIdentity | None = None,
) -> list[Finding]:
    stmt = select(Row)
    if caller is not None:
        stmt = stmt.where(
            or_(
                Row.source_type == FindingSourceType.EVAL_RUN,
                Row.source_ref_id.in_(visible_task_ids(caller)),
            )
        )
    if batch_run_id is not None:
        stmt = stmt.where(Row.batch_run_id == batch_run_id)
    if state is not None:
        stmt = stmt.where(Row.state == state)
    if source_type is not None:
        stmt = stmt.where(Row.source_type == source_type)
    return [
        Finding.model_validate(r, from_attributes=True)
        for r in db.scalars(stmt.order_by(Row.created_at, Row.finding_id))
    ]


def review(row: Row, body: FindingReview, user_id: str) -> Finding:
    legacy_external_waiver = (
        row.source_type == FindingSourceType.EVAL_RUN
        and row.state == FakeFixState.FALSE_POSITIVE_WAIVED
        and row.reviewed_by is None
        and row.reviewed_at is None
        and row.waiver_reason is None
    )
    if row.state != FakeFixState.RULE_TRIGGERED and not legacy_external_waiver:
        raise ConflictError("This finding already has a review")
    row.state = body.state
    row.waiver_reason = body.waiver_reason
    row.reviewed_at = datetime.now(UTC)
    row.reviewed_by = user_id
    return Finding.model_validate(row, from_attributes=True)


def for_run(db: Session, run_uuid: str) -> list[Finding]:
    stmt = (
        select(Row)
        .where(Row.source_type == FindingSourceType.EVAL_RUN, Row.source_ref_id == run_uuid)
        .order_by(Row.finding_id)
    )
    return [Finding.model_validate(r, from_attributes=True) for r in db.scalars(stmt)]
