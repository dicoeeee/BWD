"""Provision contract targets and scenario controls apart from port assertions.

Staging runs supply equivalent test data, upload hooks and fault controls in these
fixtures. The production Protocols never require mock-only control methods.
"""

from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from runtime_resources import local_bucket

from bwd.apps.bootstrap import build_ports
from bwd.kernel.db import Base
from bwd.kernel.settings import Settings


@pytest.fixture
def contract_settings(tmp_path: Path):
    return Settings(demo_git_dir=tmp_path, storage_bucket=f"bwd-test-{uuid4().hex}")


@pytest.fixture
def ports(contract_settings):
    return build_ports(contract_settings)


@pytest.fixture
def storage(ports, contract_settings) -> Iterator:
    store = ports.storage
    with local_bucket(store.client, contract_settings):
        yield store


@pytest.fixture(scope="module")
def eval_db(db_factory):
    # A DB with no BWD tables makes a cross-schema dependency fail in PostgreSQL.
    with db_factory() as engine:
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE SCHEMA legacy_eval")
            tables = [t for t in Base.metadata.tables.values() if t.schema == "legacy_eval"]
            Base.metadata.create_all(conn, tables=tables)
        yield engine


@pytest.fixture
def eval_api(eval_db, storage, tmp_path):
    settings = Settings(storage_bucket=storage.bucket, eval_bundle_dir=tmp_path)
    return build_ports(settings, engine=eval_db).eval_service


@pytest.fixture
def ba_feed(ports):
    return ports.ba


@pytest.fixture
def register_mr(ports):
    return ports.code_host.register


@pytest.fixture
def publish_wiki(ports):
    return ports.corp_wiki.publish


@pytest.fixture
def set_fault(monkeypatch):
    def apply(port, mode):
        monkeypatch.setattr(port, "mode", mode)

    return apply


@pytest.fixture
def fail_repro(monkeypatch, eval_api):
    def apply(failed):
        monkeypatch.setattr(eval_api, "repro_failed", failed)

    return apply


@pytest.fixture
def key():
    return uuid4().hex
