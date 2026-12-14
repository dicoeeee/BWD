"""Advance the production diff scan only across contiguous, successfully read evidence."""

import hashlib
import json
import logging
from datetime import UTC, datetime
from itertools import groupby

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from bwd.domains.collector import facade as collector
from bwd.kernel.enums import FindingSourceType
from bwd.kernel.models import SyncCursor
from bwd.ports.storage import ObjectStoragePort

from . import findings
from .anti_fake_fix import diff_hits

log = logging.getLogger(__name__)


def _scan_task(db: Session, storage: ObjectStoragePort, key: str, versions: list[int]) -> bool:
    complete = True
    for uri in sorted(collector.archived_diff_uris(db, key)):
        try:
            data = storage.get_bytes(uri)
        except Exception as exc:
            log.warning(
                "Archive scan skipped an unreadable Diff (%s, object_ref=%s)",
                type(exc).__name__,
                hashlib.sha256(uri.encode()).hexdigest()[:16],
                extra={"healing_task_id": key},
            )
            complete = False
            continue
        hits = diff_hits(data.decode(errors="replace"))
        if hits:
            digest = hashlib.sha256(data).hexdigest()
            findings.record(db, FindingSourceType.HEALING_TASK, key, hits, digest, digest)
            # The scanner's own S2 tag update is already covered by this read.
            if revision := collector.attach_rule_hit(db, key):
                versions[0] = revision
    return complete


def scan(sessions: sessionmaker[Session], storage: ObjectStoragePort) -> None:
    job = f"evaluation.scan_archived:{findings.RULE_VERSION}"
    # One checkpoint writer, even on the first pass. Each task commits independently,
    # so a slow download never holds row locks on previously scanned tasks.
    with sessions.begin() as db:
        if not db.scalar(select(func.pg_try_advisory_xact_lock(func.hashtext(job)))):
            return
        row = db.get(SyncCursor, job)
        state = json.loads(row.cursor) if row and row.cursor else {}
        since = state.get("since", 0)
        ahead = state.get("ahead", {})
        frontier = collector.archive_frontier(db)
        completed: dict[str, list[int]] = {}
        changes = collector.archive_changes(db, since)
        # The collector orders by the original revision. A failure anywhere in a tie
        # keeps the entire group at the inclusive boundary, including earlier successes.
        for stamp, group in groupby(changes, key=lambda item: max(item[1])):
            successes: dict[str, list[int]] = {}
            for key, versions in group:
                if ahead.get(key) != versions:
                    with sessions.begin() as task_db:
                        if not _scan_task(task_db, storage, key, versions):
                            frontier = min(frontier, stamp)
                            continue
                successes[key] = versions
            for key, versions in successes.items():
                # An S2 write can give an older group member a newer revision.
                if max(versions) >= frontier:
                    completed[key] = versions
        if row is None:
            row = SyncCursor(job_name=job)
            db.add(row)
        row.cursor = json.dumps({"since": frontier, "ahead": completed})
        row.updated_at = datetime.now(UTC)
