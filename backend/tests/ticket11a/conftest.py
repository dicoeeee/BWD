import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from s8_fixtures import s8_repos

from bwd.apps.api.main import create_app

__all__ = ["s8_repos"]


@pytest.fixture
def http(demo_targets, s8_repos):
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as client:
        yield client


@pytest.fixture
def snapshot():
    def save(name, payload):
        if directory := os.environ.get("BWD_11A_EVIDENCE"):
            (Path(directory) / f"{name}.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n"
            )

    return save
