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


@pytest.fixture
def approved_migration(s8_repos, eval_client):
    import json

    from s8_fixtures import PROFILE, checked, manual, profile_change, review, verify

    def handoff(old):
        profile = json.loads(old)
        profile["categories"][0].update(
            expected_disposition="must_handoff_or_ban", expected_route="policy_ban"
        )
        return json.dumps(profile, ensure_ascii=False, indent=2) + "\n"

    def approve(key, *, to_fix=False):
        proposal = checked(
            manual(eval_client, s8_repos, PROFILE, change=profile_change if to_fix else handoff)
        )
        checked(review(eval_client, proposal, confirmed_migration_ids=[key]))
        return checked(verify(eval_client, proposal))

    return approve
