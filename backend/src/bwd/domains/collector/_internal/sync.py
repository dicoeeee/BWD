"""One global BA feed. Commit facts first, then checkpoint the opaque page cursor."""

from datetime import UTC, datetime

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from bwd.kernel.errors import ConflictError
from bwd.kernel.models.collector import SyncCursor
from bwd.ports.ba import BaPlatformPort
from bwd.ports.storage import ObjectStoragePort

from .ingest import save_bundle

SYNC_BA_JOB = "collector.sync_ba"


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
