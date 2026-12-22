from collections import Counter

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, select
from sqlalchemy.exc import DataError

from bwd.kernel.db import Base
from bwd.kernel.settings import ROOT


def test_cloned_database_is_empty_at_head_and_isolated(
    engine, db_factory, migration_template, migrated
):
    from runtime_resources import admin_connection

    config = Config(ROOT / "backend/alembic.ini")
    head = ScriptDirectory.from_config(config).get_current_head()
    with admin_connection() as admin:
        assert admin.execute(
            "SELECT datallowconn FROM pg_database WHERE datname = %s", (migration_template,)
        ).fetchone() == (False,)
        assert admin.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = %s", (migration_template,)
        ).fetchone() == (0,)

    with engine.begin() as conn:
        assert conn.exec_driver_sql("SELECT current_database()").scalar_one() == engine.url.database
        assert len({engine.url.database, migration_template, migrated.url.database}) == 3
        assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == head
        tables = [
            (schema, table)
            for schema in ("public", "legacy_eval")
            for table in inspect(conn).get_table_names(schema=schema)
            if table != "alembic_version"
        ]
        assert Counter(schema for schema, _ in tables) == {"public": 28, "legacy_eval": 4}
        for table in Base.metadata.sorted_tables:
            if table.name == "skills":
                assert conn.execute(select(table.c.skill_id)).scalars().all() == ["ci-self-healing"]
            elif table.name == "skill_bindings":
                assert sorted(conn.execute(select(table.c.entry_scenario)).scalars()) == [
                    "local_compile",
                    "local_log_download",
                    "mr_pipeline",
                ]
            else:
                assert not conn.scalar(select(select(table).exists())), table.fullname
        extensions = conn.exec_driver_sql("SELECT extname FROM pg_extension").scalars()
        assert {"vector", "pg_trgm"} <= set(extensions)
        conn.exec_driver_sql("INSERT INTO sync_cursors (job_name, cursor) VALUES ('copy-a', '1')")
    with db_factory(template=migration_template) as other, other.connect() as conn:
        assert other.url.database not in (engine.url.database, migration_template)
        assert conn.exec_driver_sql("SELECT count(*) FROM sync_cursors").scalar_one() == 0
    with db_factory() as blank, blank.connect() as conn:
        assert inspect(conn).get_table_names(schema="public") == []
        assert not inspect(conn).has_schema("legacy_eval")


def test_failed_migration_drops_only_its_own_database(monkeypatch, run_resources):
    from runtime_resources import existing_databases, migrated_template

    before = run_resources.databases.copy()
    attempted = []

    def fail(config, revision):
        conn = config.attributes["connection"]
        attempted.append(conn.exec_driver_sql("SELECT current_database()").scalar_one())
        assert revision == "head"
        conn.exec_driver_sql("CREATE TABLE partial_migration (id int)")
        conn.exec_driver_sql("SELECT 1 / 0")

    monkeypatch.setattr(command, "upgrade", fail)
    with pytest.raises(DataError, match="division by zero"), migrated_template():
        pytest.fail("Failed migration produced a clone source")
    assert len(attempted) == 1 and attempted[0].startswith("bwd_tpl_")
    assert run_resources.databases - before == set(attempted)
    assert not existing_databases(attempted)


def test_interrupt_after_create_database_registers_and_drops(monkeypatch, run_resources):
    from contextlib import contextmanager

    import runtime_resources

    before = run_resources.databases.copy()
    real_admin = runtime_resources.admin_connection
    interrupted = False

    class InterruptAfterCreate:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, query, *args, **kwargs):
            nonlocal interrupted
            result = self._conn.execute(query, *args, **kwargs)
            if not interrupted and "CREATE DATABASE" in query.as_string(self._conn):
                interrupted = True
                raise KeyboardInterrupt
            return result

    @contextmanager
    def wrapped(settings=None):
        with real_admin(settings) as conn:
            yield InterruptAfterCreate(conn)

    monkeypatch.setattr(runtime_resources, "admin_connection", wrapped)
    with pytest.raises(KeyboardInterrupt), runtime_resources.migrated_template():
        pytest.fail("Interrupted template creation should not yield")
    added = run_resources.databases - before
    assert len(added) == 1 and next(iter(added)).startswith("bwd_tpl_")
    assert not runtime_resources.existing_databases(added)


def test_normal_exit_raises_object_in_use_on_leaked_connection(run_resources):
    import psycopg
    from runtime_resources import disposable_database, existing_databases

    from bwd.kernel.settings import Settings

    leaked = None
    name = None
    try:
        with pytest.raises(psycopg.errors.ObjectInUse), disposable_database() as db:
            name = db.url.database
            leaked = psycopg.connect(Settings().postgres_dsn, dbname=name)
    finally:
        if leaked is not None and not leaked.closed:
            leaked.close()
    assert name is not None and name in run_resources.databases
    assert not existing_databases([name])
