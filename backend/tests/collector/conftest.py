import pytest
from alembic import command
from alembic.config import Config

from bwd.apps.bootstrap import build_ports
from bwd.domains.collector.facade import Collector
from bwd.kernel.settings import ROOT, Settings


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
def ba(engine):
    return build_ports(Settings(), engine=engine).ba


@pytest.fixture
def storage():
    return MemoryStorage()


@pytest.fixture
def collector(engine, ba, storage):
    return Collector(engine, ba, storage)
