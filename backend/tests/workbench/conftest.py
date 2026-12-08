import pytest
from fastapi.testclient import TestClient
from kb_fixtures import kb, repos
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
def board(engine, agent, storage):
    return facade.Workbench(engine, agent, storage)


@pytest.fixture
def http(board, monkeypatch):
    monkeypatch.setattr(bootstrap, "build_workbench", lambda settings, *, engine: board)
    with TestClient(create_app(Settings()), headers={"x-bwd-user": "alpha"}) as client:
        yield client


@pytest.fixture
def graph_http(board, kb, monkeypatch):
    monkeypatch.setattr(bootstrap, "build_workbench", lambda settings, *, engine: board)
    monkeypatch.setattr(bootstrap, "build_kb", lambda settings: kb)
    with TestClient(create_app(Settings()), headers={"x-bwd-user": "reviewer"}) as client:
        yield client
