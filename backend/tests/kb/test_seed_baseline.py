import shutil
import subprocess
import sys

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.apps.bootstrap import build_kb
from bwd.kernel.models import KbSnapshot, SyncCursor
from bwd.kernel.settings import ROOT, Settings

SHARED, ALPHA, BETA = ("bwd-kb-shared", "bwd-kb-alpha", "bwd-kb-beta")
API = "/api/v1/kb"


@pytest.fixture
def kb(demo_targets, tmp_path, monkeypatch):
    engine, _, _ = demo_targets
    fixtures = shutil.copytree(ROOT / "fixtures", tmp_path / "fixtures")
    monkeypatch.setenv("BWD_FIXTURES_DIR", str(fixtures))
    monkeypatch.setenv("BWD_DEMO_GIT_DIR", str(tmp_path / "bare"))
    return build_kb(Settings(), engine=engine)


def seed(*, reset=False):
    args = [sys.executable, ROOT / "scripts/seed_demo.py", "--reset"] if reset else ["make", "seed"]
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    print(result.stdout.strip())
    return result.stdout.split("ready KB snapshot ")[1].split(",")[0]


def positions(engine):
    with Session(engine) as db:
        checkpoint = db.get_one(SyncCursor, "kb.compose")
        active = db.scalars(
            select(KbSnapshot.snapshot_id).where(KbSnapshot.is_active_release)
        ).one()
        return checkpoint.cursor, checkpoint.updated_at, active


async def revise(client, repo, snapshot_id):
    path = f"{API}/items/{repo}/CASE-0001"
    item = (
        await client.get(
            path, params={"snapshot_id": snapshot_id}, headers={"x-bwd-user": "reviewer"}
        )
    ).json()
    response = await client.put(
        path,
        headers={"x-bwd-user": "reviewer"},
        json={
            "snapshot_id": snapshot_id,
            "expected_blob_sha": item["blob_sha"],
            "markdown": item["markdown"] + "\n候选修订\n",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["commit_sha"]


async def build(client, repo, commit):
    response = await client.post(
        f"{API}/snapshots/build",
        headers={"x-bwd-user": "reviewer"},
        json={"repo_commits": {repo: commit}},
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.anyio
async def test_make_seed_preserves_confirmed_pins_and_active_release_until_reset(
    client, engine, tmp_path
):
    fixture_id = seed()
    baseline, _, release = positions(engine)
    assert baseline == release == fixture_id
    (initial,) = (await client.get(f"{API}/snapshots")).json()
    alpha = await revise(client, ALPHA, fixture_id)
    candidate = await build(client, ALPHA, alpha)
    before_seed = positions(engine)

    assert seed() == fixture_id
    after_seed = positions(engine)
    beta = await revise(client, BETA, fixture_id)
    combined = await build(client, BETA, beta)
    assert combined["repo_commits"][ALPHA]["commit_sha"] == alpha
    assert combined["parent_snapshot_id"] == candidate["snapshot_id"]
    assert after_seed == before_seed

    # A changed fixture needs a new ready snapshot while both existing pointers are in use.
    path = next((tmp_path / "fixtures/kb_repos" / SHARED).rglob("CASE-0001.md"))
    path.write_text(path.read_text() + "\n更新的演示夹具\n")
    before_seed = positions(engine)
    changed_fixture = seed()
    assert changed_fixture not in (fixture_id, combined["snapshot_id"])
    assert positions(engine) == before_seed
    route = f"{API}/items/{SHARED}/CASE-0001"
    item = (await client.get(route, params={"snapshot_id": changed_fixture})).json()
    assert item["markdown"].endswith("更新的演示夹具\n")
    assert (await client.get(route)).json()["snapshot_id"] == fixture_id

    assert seed(reset=True) == changed_fixture
    baseline, _, release = positions(engine)
    assert baseline == changed_fixture and release == fixture_id
    after_reset = await build(client, BETA, beta)
    assert after_reset["parent_snapshot_id"] == changed_fixture
    assert after_reset["repo_commits"][ALPHA] == initial["repo_commits"][ALPHA]
    assert after_reset["repo_commits"][BETA]["commit_sha"] == beta
