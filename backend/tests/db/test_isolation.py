import runpy

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine

from bwd.kernel.db import session_factory
from bwd.kernel.models import SyncCursor
from bwd.kernel.settings import ROOT, Settings


@pytest.mark.parametrize(
    "dsn",
    [
        "postgresql://127.0.0.1/bwd_migrate_test",
        "postgresql://127.0.0.1/bwd?dbname=bwd_migrate_test",
        "postgresql://example.invalid/bwd",
    ],
)
def test_scratch_refuses_unsafe_target_before_connecting(dsn, monkeypatch) -> None:
    def no_connection(*args, **kwargs):
        pytest.fail("Unsafe database target reached psycopg")

    round_trip = runpy.run_path(str(ROOT / "scripts/migrate_scratch.py"))["round_trip"]
    monkeypatch.setattr(psycopg, "connect", no_connection)
    with pytest.raises(ValueError):
        round_trip(Settings(database_url=dsn))


def test_sessions_roll_back_failed_transaction(migrated: Engine) -> None:
    sessions = session_factory(migrated)
    with pytest.raises(RuntimeError, match="rollback"), sessions.begin() as session:
        session.add(SyncCursor(job_name="test", cursor="uncommitted"))
        session.flush()
        raise RuntimeError("rollback")
    with sessions() as other:
        assert other.get(SyncCursor, "test") is None


def test_repeat_upgrade_keeps_existing_data(migrated: Engine) -> None:
    with migrated.connect() as conn:
        conn.exec_driver_sql("INSERT INTO sync_cursors (job_name, cursor) VALUES ('job', 'v2')")
        config = Config(ROOT / "backend/alembic.ini")
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
        assert conn.exec_driver_sql("SELECT cursor FROM sync_cursors").scalar_one() == "v2"
