"""HTTP clients and opt-in acceptance evidence for multi-Skill tests."""

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from s8_fixtures import s8_repos

from bwd.apps.api.main import create_app

__all__ = ["s8_repos"]


@pytest.fixture
def client_factory(demo_targets, s8_repos):
    def build():
        return TestClient(create_app(), headers={"x-bwd-user": "reviewer"})

    return build


@pytest.fixture
def http(client_factory):
    with client_factory() as client:
        yield client


@pytest.fixture
def evidence():
    def save(name: str, payload: dict) -> None:
        if directory := os.environ.get("BWD_11B_EVIDENCE"):
            out = Path(directory)
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{name}.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n"
            )

    return save
