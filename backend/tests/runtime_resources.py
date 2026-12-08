"""Isolated PostgreSQL and MinIO resources owned by one pytest process."""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
from alembic import command
from alembic.config import Config
from minio import Minio
from minio.deleteobjects import DeleteObject
from psycopg import sql
from sqlalchemy import Engine, create_engine, make_url

from bwd.kernel.settings import ROOT, Settings


def admin_connection(settings: Settings | None = None) -> psycopg.Connection:
    settings = settings or Settings()
    settings.local_database()
    return psycopg.connect(settings.postgres_dsn, dbname="postgres", autocommit=True)


def existing_databases(names: Iterable[str]) -> set[str]:
    with admin_connection() as admin:
        rows = admin.execute(
            "SELECT datname FROM pg_database WHERE datname = ANY(%s)", (list(names),)
        )
        return {row[0] for row in rows}


@dataclass
class ResourceRegistry:
    databases: set[str] = field(default_factory=set)
    buckets: dict[str, Minio] = field(default_factory=dict)

    def verify_cleanup(self) -> None:
        databases = existing_databases(self.databases) if self.databases else set()
        buckets = {name for name, client in self.buckets.items() if client.bucket_exists(name)}
        assert not (databases or buckets), f"Leaked databases {databases}, buckets {buckets}"


# Retain successful allocations after DROP so session teardown checks the actual services.
created = ResourceRegistry()


def _drop_database(settings: Settings, name: str, *, force: bool) -> None:
    ident = sql.Identifier(name)
    with admin_connection(settings) as admin:
        if force:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(ident))
            return
        try:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(ident))
        except psycopg.errors.ObjectInUse:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(ident))
            raise


@contextmanager
def disposable_database(*, template="template0", prefix="bwd_test") -> Iterator[Engine]:
    settings = Settings()
    name = f"{prefix}_{uuid4().hex}"
    ident = sql.Identifier(name)
    failed = False
    created.databases.add(name)
    try:
        with admin_connection(settings) as admin:
            admin.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(ident, sql.Identifier(template))
            )
        url = make_url(settings.postgres_dsn).set(
            drivername="postgresql+psycopg", database=name, query={}
        )
        engine = create_engine(url)
        try:
            with engine.connect() as conn:
                assert conn.exec_driver_sql("SELECT current_database()").scalar_one() == name
            yield engine
        finally:
            engine.dispose()
    except BaseException:
        failed = True
        raise
    finally:
        _drop_database(settings, name, force=failed)


def upgrade(engine: Engine) -> None:
    with engine.begin() as conn:
        config = Config(ROOT / "backend/alembic.ini")
        config.attributes["connection"] = conn
        command.upgrade(config, "head")


@contextmanager
def migrated_template() -> Iterator[str]:
    with disposable_database(prefix="bwd_tpl") as engine:
        upgrade(engine)
        engine.dispose()
        name = engine.url.database
        assert name is not None
        with admin_connection() as admin:
            admin.execute(
                sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS false").format(sql.Identifier(name))
            )
        yield name


def empty_and_remove_bucket(client: Minio, bucket: str) -> None:
    objects = (DeleteObject(row.object_name) for row in client.list_objects(bucket, recursive=True))
    errors = [f"{bucket}/{err.name} ({err.code})" for err in client.remove_objects(bucket, objects)]
    if errors:
        raise RuntimeError("MinIO delete failed: " + ", ".join(errors))
    client.remove_bucket(bucket)


@contextmanager
def local_bucket(client: Minio, settings: Settings) -> Iterator[None]:
    if urlsplit(settings.storage_url).hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("Expected a loopback MinIO endpoint")
    bucket = settings.storage_bucket
    created.buckets[bucket] = client
    try:
        client.make_bucket(bucket)
        yield
    finally:
        if client.bucket_exists(bucket):
            empty_and_remove_bucket(client, bucket)
