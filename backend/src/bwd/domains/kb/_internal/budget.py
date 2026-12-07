"""Serialize one failure object's accounting across processes and both content sources."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from time import monotonic
from typing import cast

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from bwd.kernel.errors import BwdError
from bwd.kernel.models.kb import KbSnapshot, KbUsageLog

from .graph_query import ready_snapshot
from .tool_types import AgentQuery


class BudgetExhausted(BwdError):
    code = "KB_BUDGET_EXHAUSTED"


class DeadlineExceeded(BwdError):
    code = "KB_DEADLINE_EXCEEDED"


def check_limit(searches: int, reads: int) -> None:
    if searches > 3 or reads > 3:
        raise BudgetExhausted(
            "Failure object retrieval budget exhausted",
            detail={"limit": 3, "resource": "search" if searches > 3 else "read"},
        )


def clock(db: Session) -> datetime:
    return db.execute(select(func.clock_timestamp())).scalar_one()


@contextmanager
def account(
    engine: Engine,
    query: AgentQuery,
    action: str,
    product: str,
    default_snapshot: str | None,
    *,
    wiki: bool = False,
) -> Iterator[tuple[Session, KbUsageLog, KbSnapshot | None]]:
    start = monotonic()
    with Session(engine) as db, db.begin():
        db.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtext(query.run_id), func.hashtext(query.failure_object_key)
                )
            )
        )
        logs = KbUsageLog
        counts = db.execute(
            select(
                func.min(logs.budget_started_at),
                func.count().filter(logs.counted_as_search),
                func.sum(func.greatest(1, func.cardinality(logs.read_node_ids))).filter(
                    logs.counted_as_doc_read
                ),
            ).where(
                logs.run_id == query.run_id, logs.failure_object_key == query.failure_object_key
            )
        ).one()
        first, searches, reads = cast(tuple[datetime | None, int, int | None], counts)
        now = clock(db)
        deadline = (first or now) + timedelta(seconds=60)
        if now >= deadline:
            raise DeadlineExceeded("Failure object retrieval deadline exceeded")
        search = action in {"grep", "search", "wiki_search"}
        check_limit(searches + search, (reads or 0) + (action == "read"))
        snap = None if wiki else ready_snapshot(db, query.snapshot_id or default_snapshot)
        log = KbUsageLog(
            run_id=query.run_id,
            failure_object_key=query.failure_object_key,
            budget_started_at=first or now,
            product_id=product,
            project_id=query.project,
            case_source_id="corp-wiki" if wiki else "bwd-kb",
            snapshot_id=snap.snapshot_id if snap else None,
            action=action,
            counted_as_search=search,
            counted_as_doc_read=action == "read",
            read_node_ids=[],
            filters=query.model_dump(
                mode="json",
                exclude_none=True,
                exclude={"run_id", "failure_object_key", "query", "pattern"},
            ),
        )
        yield db, log, snap
        check_limit(
            searches + search,
            (reads or 0) + (max(1, len(log.read_node_ids)) if log.counted_as_doc_read else 0),
        )
        log.latency_ms = round(1000 * (monotonic() - start))
        if clock(db) >= deadline:
            raise DeadlineExceeded("Failure object retrieval deadline exceeded")
        db.add(log)
