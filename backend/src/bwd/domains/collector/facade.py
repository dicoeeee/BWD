"""Public interface of the collector domain."""

from collections.abc import Iterator
from datetime import UTC, datetime

from sqlalchemy import Engine, Select, select, text
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.db import session_factory
from bwd.kernel.enums import SignalTagBase
from bwd.kernel.errors import NotFoundError
from bwd.kernel.models.collector import HealingRound, HealingTask
from bwd.ports.ba import BaPlatformPort
from bwd.ports.code_host import CodeHostMrPort
from bwd.ports.storage import ObjectStoragePort

from ._internal import audit, backfill, sync
from ._internal.audit import UNKNOWN_CATEGORY, resolved_primary_category
from ._internal.ingest import save_bundle
from ._internal.report import classification_name
from ._internal.signals import refresh_archived_tags
from ._internal.views import (
    AttributionView,
    DetailFilter,
    TaskDetail,
    TaskFilter,
    TaskPage,
    classification_categories,
)

SYNC_BA_JOB = sync.SYNC_BA_JOB
SYNC_MR_JOB = backfill.SYNC_MR_JOB

__all__ = [
    "SYNC_BA_JOB",
    "SYNC_MR_JOB",
    "UNKNOWN_CATEGORY",
    "AttributionView",
    "Collector",
    "DetailFilter",
    "TaskDetail",
    "TaskFilter",
    "TaskPage",
    "classification_categories",
    "classification_name",
    "resolved_primary_category",
]


class Collector:
    def __init__(
        self,
        engine: Engine,
        ba: BaPlatformPort,
        storage: ObjectStoragePort,
        code_host: CodeHostMrPort | None = None,
    ):
        self._engine = engine
        self._ba = ba
        self._host = code_host
        self._storage = storage
        self._read = session_factory(engine.execution_options(isolation_level="REPEATABLE READ"))

    @property
    def _code_host(self) -> CodeHostMrPort:
        if self._host is None:
            raise RuntimeError("MR collection requires a CodeHostMrPort")
        return self._host

    def sync_ba(self) -> int:
        return sync.sync_ba(self._engine, self._ba, self._storage)

    def sync_mr_backfill(self, *, as_of: datetime | None = None) -> int:
        return backfill.sync_mr_backfill(
            self._engine, self._ba, self._code_host, self._storage, as_of or datetime.now(UTC)
        )

    def record_validation_facts(
        self, healing_task_id: str, *, rule_hit: bool = False, manifest_error: bool = False
    ) -> None:
        """Receive a known validator hit. Collector never scans code or verifies compliance."""
        with Session(self._engine) as db, db.begin():
            task = db.get(HealingTask, healing_task_id, with_for_update=True)
            if task is None:
                raise NotFoundError("Task not found")
            self._apply_validation(task, rule_hit, manifest_error)

    @staticmethod
    def _apply_validation(task: HealingTask, rule_hit: bool, manifest_error: bool) -> None:
        tags: list[str] = []
        if rule_hit:
            tags.append(SignalTagBase.FAKE_FIX_RULE_TRIGGERED)
        if manifest_error:
            tags.append(SignalTagBase.MANIFEST_ERROR)
        tags.extend(
            t
            for t in task.signal_tags
            if not (rule_hit and t == SignalTagBase.SINGLE_ROUND_CLEAN_PASS)
        )
        result = list(dict.fromkeys(tags))
        if result != task.signal_tags:
            task.signal_tags = result
            task.updated_at = datetime.now(UTC)

    def refresh_archived_task(
        self,
        db: Session,
        healing_task_id: str,
        *,
        refresh_signals: bool = True,
        rule_hit: bool = False,
    ) -> None:
        """Derive S2 for an existing archive without replacing its original BA evidence."""
        task = db.get_one(HealingTask, healing_task_id, with_for_update=True)
        if refresh_signals:
            refresh_archived_tags(db, task, self._storage)
        if rule_hit and SignalTagBase.FAKE_FIX_RULE_TRIGGERED not in task.signal_tags:
            self._apply_validation(task, rule_hit=True, manifest_error=False)
        if task.repo_id and task.mr_iid:
            backfill.sync_task(db, healing_task_id, self._ba, self._code_host, self._storage)

    def replay_task(self, db: Session, healing_task_id: str, *, rule_hit: bool = False) -> int:
        """Import historical BA and MR facts without advancing the live BA cursor."""
        bundle = self._ba.get_task_bundle(healing_task_id)
        save_bundle(db, self._ba, self._storage, bundle)
        task = db.get_one(HealingTask, healing_task_id)
        if rule_hit:
            self._apply_validation(task, rule_hit=True, manifest_error=False)
        if task.repo_id and task.mr_iid:
            life = self._code_host.get_mr_lifecycle(task.repo_id, task.mr_iid)
            backfill.reconcile(
                db,
                task,
                life,
                self._code_host,
                self._storage,
                clicked=bundle.click_apply_event,
                clicked_at=bundle.click_apply_at,
            )
        return len(bundle.rounds)

    def list_tasks(self, caller: TrustedCallerIdentity, query: TaskFilter) -> TaskPage:
        with self._read() as db:
            return audit.list_tasks(db, caller, query)

    def get_task(
        self, caller: TrustedCallerIdentity, healing_task_id: str, query: DetailFilter
    ) -> TaskDetail:
        with self._read() as db:
            return audit.get_task(db, caller, healing_task_id, query, self._storage)


def visible_task_ids(caller: TrustedCallerIdentity) -> Select[str]:
    return select(HealingTask.healing_task_id).where(
        HealingTask.product_id.in_(caller.allowed_products),
        HealingTask.project_id.in_(caller.allowed_projects),
    )


def lock_visible_task(db: Session, caller: TrustedCallerIdentity, task_id: str) -> bool:
    """Keep the task's grants stable until the review transaction finishes."""
    stmt = visible_task_ids(caller).where(HealingTask.healing_task_id == task_id)
    return db.scalar(stmt.with_for_update(read=True)) is not None


def archive_frontier(db: Session) -> int:
    # Never cross an open writer: it can still publish an earlier row version.
    return int(db.execute(text("SELECT pg_snapshot_xmin(pg_current_snapshot())")).scalar_one())


def archive_changes(db: Session, since: int) -> Iterator[tuple[str, list[int]]]:
    # PG16 assigns xmin on every insert/update, including round-only corrections.
    # Lift 32-bit xmin into the snapshot's 64-bit epoch before comparing watermarks.
    # Version vectors distinguish out-of-order commits to different rounds of one task.
    query = text("""
        WITH versions AS (
            SELECT healing_task_id, 0 AS part, xmin::text::bigint AS xid FROM healing_tasks
            UNION ALL
            SELECT healing_task_id, round_no, xmin::text::bigint FROM healing_rounds
        ), horizon AS (
            SELECT pg_snapshot_xmax(pg_current_snapshot())::text::bigint AS next_id
        ), revisions AS (
            SELECT healing_task_id, part,
                   next_id - 1 - mod(next_id - 1 - xid + 4294967296, 4294967296) AS revision
              FROM versions CROSS JOIN horizon
        )
        SELECT healing_task_id, array_agg(revision ORDER BY part) AS revisions
          FROM revisions
         GROUP BY healing_task_id
        HAVING max(revision) >= :since
         ORDER BY max(revision), healing_task_id
    """)
    result = db.execute(query.execution_options(yield_per=200), {"since": since})
    for row in result:
        yield row.healing_task_id, row.revisions


def archived_diff_uris(db: Session, key: str) -> set[str]:
    task = db.get(HealingTask, key, with_for_update=True)
    if task is None:
        return set()
    uris = {task.candidate_diff_uri} if task.candidate_diff_uri else set()
    artifacts: dict[str, object]
    for artifacts in db.scalars(
        select(HealingRound.artifacts_uris).where(HealingRound.healing_task_id == key)
    ):
        uri: object = artifacts.get("candidate_diff")
        if isinstance(uri, str):
            uris.add(uri)
    return uris


def attach_rule_hit(db: Session, key: str) -> int | None:
    task = db.get_one(HealingTask, key)
    Collector._apply_validation(task, rule_hit=True, manifest_error=False)
    if not db.is_modified(task):
        return None
    db.flush()
    return int(db.execute(text("SELECT pg_current_xact_id()")).scalar_one())
