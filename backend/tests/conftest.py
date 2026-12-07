"""Live PostgreSQL tests never migrate, truncate or insert into the working database."""

from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from minio import Minio
from psycopg import sql
from sqlalchemy import Engine, create_engine, make_url

from bwd.adapters.mock.ba import BaPlatformMock
from bwd.apps.bootstrap import build_ports
from bwd.domains.collector.facade import Collector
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


class MemoryStorage:
    """Assert that a failed page or a retry cannot overwrite committed evidence."""

    def __init__(self):
        self.objects = {}
        self.reads = []

    def put_bytes(self, key, data):
        uri = f"s3://test/{key}"
        assert self.objects.setdefault(uri, data) == data
        return uri

    def get_bytes(self, uri):
        self.reads.append(uri)
        return self.objects[uri]

    def exists(self, uri):
        return uri in self.objects


@pytest.fixture
def engine(db_factory):
    with db_factory() as engine:
        with engine.connect() as conn:
            config = Config(ROOT / "backend/alembic.ini")
            config.attributes["connection"] = conn
            command.upgrade(config, "head")
        yield engine


@pytest.fixture
def demo_targets(engine, monkeypatch):
    settings = Settings()
    endpoint = urlsplit(settings.storage_url)
    assert endpoint.hostname in ("localhost", "127.0.0.1", "::1")
    client = Minio(
        endpoint.netloc,
        access_key=settings.storage_access_key.get_secret_value(),
        secret_key=settings.storage_secret_key.get_secret_value(),
        secure=endpoint.scheme == "https",
        region=settings.storage_region,
    )
    bucket = f"bwd-test-{uuid4().hex}"
    monkeypatch.setenv("BWD_DATABASE_URL", engine.url.render_as_string(hide_password=False))
    monkeypatch.setenv("BWD_STORAGE_BUCKET", bucket)
    client.make_bucket(bucket)
    try:
        yield engine, client, bucket
    finally:
        for item in client.list_objects(bucket, recursive=True):
            client.remove_object(bucket, item.object_name)
        client.remove_bucket(bucket)


@pytest.fixture
def ba():
    # Five live scenarios isolate cursor, recovery and scope assertions from demo history.
    return BaPlatformMock(Settings().fixtures_dir / "ba_and_mr_samples", include_history=False)


@pytest.fixture
def storage():
    return MemoryStorage()


@pytest.fixture
def host(engine):
    return build_ports(Settings(), engine=engine).code_host


@pytest.fixture
def collector(engine, ba, storage, host):
    return Collector(engine, ba, storage, host)
