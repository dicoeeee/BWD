"""Live PostgreSQL tests never migrate, truncate or insert into the working database."""

from collections.abc import Iterator
from uuid import uuid4

import pytest
from kb_fixtures import Repos
from runtime_resources import created, disposable_database, local_bucket, migrated_template, upgrade
from seed_fixtures import configure_seed_copy
from sqlalchemy import Engine

from bwd.adapters.mock.ba import BaPlatformMock
from bwd.adapters.mock.storage import MinioStorage
from bwd.apps.bootstrap import build_ports
from bwd.domains.collector.facade import Collector
from bwd.kernel.settings import Settings


@pytest.fixture(scope="session", autouse=True)
def run_resources():
    yield created
    created.verify_cleanup()


@pytest.fixture(scope="session")
def db_factory():
    return disposable_database


@pytest.fixture(scope="session")
def migrated() -> Iterator[Engine]:
    with disposable_database() as engine:
        upgrade(engine)
        yield engine


@pytest.fixture(scope="session")
def migration_template():
    with migrated_template() as name:
        yield name


@pytest.fixture(scope="session")
def kb_repo_template(tmp_path_factory):
    return Repos.build(tmp_path_factory.mktemp("kb-template"))


@pytest.fixture
def no_history_seed(tmp_path, monkeypatch):
    return configure_seed_copy(tmp_path, monkeypatch)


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
def engine(db_factory, migration_template):
    with db_factory(template=migration_template) as engine:
        yield engine


@pytest.fixture
def demo_targets(engine, monkeypatch):
    bucket = f"bwd-test-{uuid4().hex}"
    settings = Settings(storage_bucket=bucket)
    client = MinioStorage(settings).client
    monkeypatch.setenv("BWD_DATABASE_URL", engine.url.render_as_string(hide_password=False))
    monkeypatch.setenv("BWD_STORAGE_BUCKET", bucket)
    monkeypatch.setenv("BWD_SEED_PROFILE", "legacy")
    with local_bucket(client, settings):
        yield engine, client, bucket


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
