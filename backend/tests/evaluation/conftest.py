import pytest
from fastapi.testclient import TestClient

from bwd.apps.api.main import create_app


@pytest.fixture
def eval_client(demo_targets):
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as client:
        yield client
