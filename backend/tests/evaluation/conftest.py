import pytest
from fastapi.testclient import TestClient
from s8_fixtures import candidate, s8_repos

__all__ = ["s8_repos"]

from bwd.apps.api.main import create_app


@pytest.fixture
def eval_client(demo_targets):
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as client:
        yield client


@pytest.fixture
def verified_candidate(s8_repos, demo_targets):
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as http:
        return candidate(http, s8_repos)


@pytest.fixture
def no_history_eval_client(no_history_seed, request):
    # create_app() captures Settings. Resolve the standard HTTP client after configuring the copy.
    return request.getfixturevalue("eval_client")
