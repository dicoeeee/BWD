"""One global BA feed. Commit facts first, then checkpoint the opaque page cursor."""

from datetime import UTC, datetime

from sqlalchemy import Engine, func, or_, select
from sqlalchemy.orm import Session

from bwd.kernel.enums import SignalTagBase
from bwd.kernel.errors import ConflictError
from bwd.kernel.models.collector import HealingTask, SyncCursor
from bwd.ports.ba import BaPlatformPort
from bwd.ports.storage import ObjectStoragePort

from .ingest import save_bundle
from .signals import refresh_archived_tags

SYNC_BA_JOB = "collector.sync_ba"


def _tag_legacy_archive(db: Session, storage: ObjectStoragePort) -> None:
    # The v1 pass could finish before local handoffs were eligible.
    marker = "collector.s2_archive_v2"
    if db.get(SyncCursor, marker):
        return
    missing = (
        select(HealingTask)
        .where(
            or_(
                HealingTask.signal_tags == [],
                HealingTask.signal_tags.contains([SignalTagBase.LOCAL_PASS_OUTER_FAIL]),
                HealingTask.outer_final_status == "not_applicable",
            )
        )
        .order_by(HealingTask.healing_task_id)
        .with_for_update()
    )
    found = False
    for task in db.scalars(missing.execution_options(yield_per=200)):
        refresh_archived_tags(db, task, storage)
        found = True
    if found:
        db.add(SyncCursor(job_name=marker, cursor="complete"))


def sync_ba(engine: Engine, ba: BaPlatformPort, storage: ObjectStoragePort) -> int:
    # The lock must span both commits, including when there is no cursor row yet.
    # Detach the connection so PostgreSQL releases the session lock on close
    # (also on a crash), and a locked connection never returns to the pool.
    with engine.connect() as conn:
        conn.detach()
        with Session(conn, expire_on_commit=False) as db:
            with db.begin():
                if not db.scalar(select(func.pg_try_advisory_lock(func.hashtext(SYNC_BA_JOB)))):
                    return 0
                checkpoint = db.get(SyncCursor, SYNC_BA_JOB)
                if checkpoint and checkpoint.cursor:
                    # Ticket 04 can have a fully advanced BA cursor and untagged archived tasks.
                    _tag_legacy_archive(db, storage)
            cursor = checkpoint.cursor if checkpoint else None
            count = 0
            while True:
                page = ba.list_updated_tasks(cursor, limit=200)
                if not page.items and not page.has_more:
                    return count
                if not page.items or not page.next_cursor or page.next_cursor == cursor:
                    raise ConflictError("BA page has no advancing cursor")
                with db.begin():
                    for item in page.items:
                        bundle = ba.get_task_bundle(item.healing_task_id)
                        if (
                            bundle.task.healing_task_id != item.healing_task_id
                            or bundle.task.ba_updated_at < item.ba_updated_at
                        ):
                            raise ConflictError("BA bundle does not match the listed task")
                        save_bundle(db, ba, storage, bundle)

                # If this transaction fails, the next run replays the committed page.
                with db.begin():
                    if checkpoint is None:
                        checkpoint = SyncCursor(job_name=SYNC_BA_JOB)
                        db.add(checkpoint)
                    checkpoint.cursor = page.next_cursor
                    checkpoint.updated_at = datetime.now(UTC)
                count += len(page.items)
                cursor = page.next_cursor
                if not page.has_more:
                    return count
