"""S2 objective facts from archived BA rounds and the external validator."""

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.kernel.enums import ClassificationDisposition as Disposition
from bwd.kernel.enums import SignalTagBase as Tag
from bwd.kernel.models.collector import HealingRound, HealingTask, RoundClassification
from bwd.ports.storage import ObjectStoragePort

from .report import parse_report

_HANDOFF_FINAL_STATUSES = ("skip", "not_applicable")


def outer_run_id(value: str | None) -> str | None:
    return value if value and not value.isspace() else None


def objective_tags(
    final: str,
    extraction: str,
    rounds: Sequence[HealingRound],
    classifications: Sequence[RoundClassification],
    *,
    rule_hit: bool = False,
    manifest_error: bool = False,
    require_outer_receipt: bool = False,
) -> list[str]:
    tags: list[str] = []
    if rule_hit:
        tags.append(Tag.FAKE_FIX_RULE_TRIGGERED)
    if extraction == "failed_missing" or manifest_error:
        tags.append(Tag.MANIFEST_ERROR)
    if not rounds:
        return tags
    ordered = sorted(rounds, key=lambda row: row.round_no)
    last = ordered[-1]
    if require_outer_receipt:
        if outer_run_id(last.outer_verify_run_id) is not None:
            final = last.outer_verify_status or "no_receipt"
        elif final in ("success", "failed"):
            final = "no_receipt"
    for row in ordered:
        if require_outer_receipt and outer_run_id(row.outer_verify_run_id) is None:
            continue
        if row.agent_report_outcome == "local_verified" and row.outer_verify_status == "failed":
            tags.append(f"{Tag.LOCAL_PASS_OUTER_FAIL}@round{row.round_no}")
    if final == "failed" and any(r.scheduler_exit_reason == "timeout_30m" for r in ordered):
        tags.append(Tag.TIMEOUT_FAIL)
    if final == "success":
        if last.scheduler_exit_reason == "timeout_30m" and last.outer_verify_status == "success":
            tags.append(Tag.TIMEOUT_SUCCESS)
        if len(ordered) >= 2:
            tags.append(Tag.MULTI_ROUND_SUCCESS)
        elif last.round_no == 1 and not rule_hit:
            tags.append(Tag.SINGLE_ROUND_CLEAN_PASS)
    if final in _HANDOFF_FINAL_STATUSES and last.agent_report_outcome in (
        "repair_advised",
        "unresolved",
    ):
        # A restriction on one failure object does not exempt a different fixable object.
        routes = [c for c in classifications if c.round_no == last.round_no]
        restricted = [
            c.policy_banned or c.selected_disposition != Disposition.STANDARD_FLOW for c in routes
        ]
        expected = bool(routes) and all(restricted)
        if last.agent_report_outcome == "unresolved":
            # A search/browse with zero hits is not an accessed case document.
            has_case = any(
                r.get("hit_count", bool(r.get("page_id") or r.get("node_ref")))
                for r in last.case_access_records
            )
            tags.append(
                Tag.POLICY_EXPECTED_HANDOFF if expected and not has_case else Tag.UNRESOLVED
            )
        elif expected:
            tags.append(Tag.POLICY_EXPECTED_HANDOFF)
        elif routes and not all(restricted):
            tags.append(Tag.STD_FLOW_TO_ADVISED)
    return tags


def refresh_tags(
    db: Session,
    task: HealingTask,
    *,
    manifest_error: bool = False,
    archive: ObjectStoragePort | None = None,
) -> None:
    key = task.healing_task_id
    rounds = db.scalars(select(HealingRound).filter_by(healing_task_id=key)).all()
    routes = list(db.scalars(select(RoundClassification).filter_by(healing_task_id=key)))
    last = max(rounds, key=lambda r: r.round_no, default=None)
    if (
        archive
        and last
        and task.outer_final_status in _HANDOFF_FINAL_STATUSES
        and not any(c.round_no == last.round_no for c in routes)
        and (uri := last.artifacts_uris.get("report"))
    ):
        # The original demo snapshots have raw reports but no derived classification rows.
        report = parse_report(archive.get_bytes(uri))
        if report.invocation_id in (None, last.invocation_id):
            routes.extend(
                RoundClassification(round_no=last.round_no, **c.model_dump())
                for c in report.classifications
            )
    tags = objective_tags(
        task.outer_final_status,
        task.diff_extract_status,
        rounds,
        routes,
        require_outer_receipt=task.entry_scenario == "version_pipeline",
        rule_hit=Tag.FAKE_FIX_RULE_TRIGGERED in task.signal_tags,
        manifest_error=manifest_error,
    )
    if tags != task.signal_tags:
        task.signal_tags = tags
        task.updated_at = datetime.now(UTC)


def refresh_archived_tags(db: Session, task: HealingTask, storage: ObjectStoragePort) -> None:
    refresh_tags(
        db,
        task,
        archive=storage,
        manifest_error=(
            task.diff_extract_status == "extracted" and Tag.MANIFEST_ERROR in task.signal_tags
        ),
    )
