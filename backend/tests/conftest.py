"""Live PostgreSQL tests never migrate, truncate or insert into the working database."""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import Engine, create_engine, make_url

from bwd.kernel.settings import ROOT, Settings


@contextmanager
def disposable_database() -> Iterator[Engine]:
    settings = Settings()
    settings.local_database()
    url = make_url(settings.postgres_dsn)
    name = f"bwd_test_{uuid4().hex}"
    with psycopg.connect(settings.postgres_dsn, dbname="postgres", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
        try:
            url = url.set(drivername="postgresql+psycopg", database=name, query={})
            engine = create_engine(url)
            try:
                with engine.connect() as conn:
                    assert conn.exec_driver_sql("SELECT current_database()").scalar_one() == name
                yield engine
            finally:
                engine.dispose()
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@pytest.fixture(scope="session")
def db_factory():
    return disposable_database


@pytest.fixture(scope="session")
def migrated() -> Iterator[Engine]:
    with disposable_database() as engine:
        with engine.connect() as conn:
            config = Config(ROOT / "backend/alembic.ini")
            config.attributes["connection"] = conn
            command.upgrade(config, "head")
        yield engine
