"""Public interface of the collector domain."""

from sqlalchemy import Engine

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.db import session_factory
from bwd.ports.ba import BaPlatformPort
from bwd.ports.storage import ObjectStoragePort

from ._internal import audit, sync
from ._internal.views import DetailFilter, TaskDetail, TaskFilter, TaskPage

SYNC_BA_JOB = sync.SYNC_BA_JOB

__all__ = ["SYNC_BA_JOB", "Collector", "DetailFilter", "TaskDetail", "TaskFilter", "TaskPage"]


class Collector:
    def __init__(self, engine: Engine, ba: BaPlatformPort, storage: ObjectStoragePort):
        self._engine = engine
        self._ba = ba
        self._storage = storage
        self._read = session_factory(engine.execution_options(isolation_level="REPEATABLE READ"))

    def sync_ba(self) -> int:
        return sync.sync_ba(self._engine, self._ba, self._storage)

    def list_tasks(self, caller: TrustedCallerIdentity, query: TaskFilter) -> TaskPage:
        with self._read() as db:
            return audit.list_tasks(db, caller, query)

    def get_task(
        self, caller: TrustedCallerIdentity, healing_task_id: str, query: DetailFilter
    ) -> TaskDetail:
        with self._read() as db:
            return audit.get_task(db, caller, healing_task_id, query, self._storage)
