"""Git and HTTP fixtures for the ticket 11 four-party review counterexamples."""

import difflib
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from s8_fixtures import ENTERPRISE, WB, s8_repos

from bwd.adapters.git import git
from bwd.apps.api.main import create_app

__all__ = ["s8_repos", "reviewer"]


@pytest.fixture
def reviewer(s8_repos, demo_targets):
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as http:
        yield http


def publish_files(repos, files, *, verified=False):
    tree = repos.root / ENTERPRISE
    for name, content in files.items():
        path = tree / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    git(tree, "add", ".")
    git(tree, "commit", "-qm", "Enterprise configurations")
    bare = repos.root / (ENTERPRISE + ".git")
    git(tree, "push", str(bare), "main")
    if verified:
        git(bare, "update-ref", "refs/bwd/seed", "main")
    return git(tree, "rev-parse", "HEAD").strip()


def new_file(http, repo, path, content, base="main", **extra):
    patch = "".join(difflib.unified_diff([], content.splitlines(True), "/dev/null", "b/" + path))
    return http.post(
        WB + "/proposals",
        json=dict(target_repo=repo, target_files=[path], base_version=base, git_diff_text=patch)
        | extra,
    )


def snapshot(name, *responses, **facts):
    """Opt-in acceptance evidence from actual ASGI requests, with no credentials or cookies."""
    root = os.getenv("BWD_REWORK11_EVIDENCE")
    if not root:
        return
    exchanges = []
    for response in responses:
        req = response.request
        exchanges.append(
            dict(
                method=req.method,
                path=req.url.raw_path.decode(),
                request=json.loads(req.content) if req.content else None,
                status=response.status_code,
                response=response.json(),
            )
        )
    (Path(root) / (name + ".json")).write_text(
        json.dumps(
            dict(exchanges=exchanges, facts=facts), ensure_ascii=False, separators=(",", ":")
        )
        + "\n"
    )
