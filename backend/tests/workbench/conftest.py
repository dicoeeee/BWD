import pytest
from fastapi.testclient import TestClient
from kb_fixtures import kb, repos
from pydantic import SecretStr
from workbench_fixtures import RecordingAgent

from bwd.apps import bootstrap
from bwd.apps.api.main import create_app
from bwd.domains.workbench import facade
from bwd.kernel.settings import Settings

__all__ = ["kb", "repos"]


@pytest.fixture
def agent():
    return RecordingAgent()


@pytest.fixture
def workbench_settings(engine):
    return Settings(database_url=SecretStr(engine.url.render_as_string(hide_password=False)))


@pytest.fixture
def board(engine, agent, storage, workbench_settings):
    return facade.Workbench(engine, agent, storage, settings=workbench_settings)


@pytest.fixture
def http(board, workbench_settings, monkeypatch):
    monkeypatch.setattr(bootstrap, "build_workbench", lambda settings, *, engine: board)
    with TestClient(create_app(workbench_settings), headers={"x-bwd-user": "alpha"}) as client:
        yield client


@pytest.fixture
def graph_http(board, kb, workbench_settings, monkeypatch):
    monkeypatch.setattr(bootstrap, "build_workbench", lambda settings, *, engine: board)
    monkeypatch.setattr(bootstrap, "build_kb", lambda settings: kb)
    with TestClient(create_app(workbench_settings), headers={"x-bwd-user": "reviewer"}) as client:
        yield client
