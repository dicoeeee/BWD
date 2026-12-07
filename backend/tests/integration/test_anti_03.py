"""Replay two product updates through the same HTTP tools a controlled agent calls."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from bwd.adapters.mock.auth import MockHeaderAuth
from bwd.kernel.auth import TrustedCallerIdentity

pytestmark = pytest.mark.anyio
API = "/api/v1/kb/tools/"
ALPHA = "bwd-kb-alpha"
BETA = "bwd-kb-beta"
CENTER = ALPHA + ":CASE-0001"
OTHER = ALPHA + ":CASE-0002"


async def test_anti_03(client, kb, repos, monkeypatch):
    original = MockHeaderAuth.resolve_caller

    def identities(directory, headers):
        if headers.get("x-bwd-user") == "payments-engineer":
            return TrustedCallerIdentity(
                user_id="payments-engineer",
                allowed_products={"alpha"},
                allowed_projects={"payments"},
            )
        return original(directory, headers)

    monkeypatch.setattr(MockHeaderAuth, "resolve_caller", identities)
    for node in ("CASE-0001", "CASE-0002"):
        repos.change(ALPHA, node, access_scope="internal-public")
    repos.links(
        ALPHA,
        [{"src_ref": "CASE-0001", "dst_ref": "CASE-0002", "edge_type": "CONFLICTS_WITH"}],
        access_scope="project:alpha/payments",
    )
    old = kb.build({ALPHA: repos.commit(ALPHA)}).snapshot_id
    counter = 0

    async def post(tool, snap, user="alpha", **args):
        nonlocal counter
        counter += 1
        return await client.post(
            API + tool,
            headers={"x-bwd-user": user},
            json={
                "run_id": "anti03",
                "failure_object_key": str(counter),
                "product": "alpha",
                "snapshot_id": snap,
                **args,
            },
        )

    async def check(snap, user, visible):
        graph = (await post("graph", snap, user, node_ref=CENTER, hops=1)).json()
        read = (await post("read", snap, user, node_ref=CENTER)).json()
        result = (
            await post("search", snap, user, query="兼容模块误继承 Java 17 编译目标", limit=20)
        ).json()
        assert graph["snapshot_id"] == read["snapshot_id"] == result["snapshot_id"] == snap
        assert (
            any(
                e["edge_type"] == "CONFLICTS_WITH" and e["dst_ref"] == OTHER for e in graph["edges"]
            )
            == visible
        )
        assert (OTHER in read["inline_refs"]) == visible
        card = next(i for i in result["items"] if i["node_ref"] == CENTER)
        assert ("CONFLICTS_WITH " + OTHER in card["conflict_warnings"]) == visible
        assert (await post("read", snap, user, node_ref=OTHER)).status_code == 200
        return graph

    await check(old, "alpha", False)
    await check(old, "payments-engineer", True)
    denied = await post("graph", old, node_ref=CENTER, project="payments")
    assert denied.status_code == 403 and denied.json()["code"] == "FORBIDDEN"
    shared = (await post("read", old, node_ref="shared:CASE-0001")).json()
    own = (await post("read", old, node_ref=CENTER)).json()
    assert shared["node_ref"] != own["node_ref"] and shared["version"] != own["version"]
    repos.links(ALPHA, [])
    for repo in (ALPHA, BETA):
        repos.change(repo, "CASE-0001", pattern_id="PAT-NEW")

    def publish(repo):
        return kb.build({repo: repos.commit(repo)})

    with ThreadPoolExecutor(2) as pool:
        snapshots = list(pool.map(publish, [ALPHA, BETA]))
    latest = next(s for s in snapshots if s.parent_snapshot_id != old)
    assert {r: v.commit_sha for r, v in latest.repo_commits.items()} == repos.heads
    current = await check(latest.snapshot_id, "payments-engineer", False)
    assert any(n["node_ref"] == "pat:PAT-NEW" for n in current["nodes"])
    replay = await check(old, "payments-engineer", True)
    assert any(n["node_ref"] == "pat:PAT-DEMO-002" for n in replay["nodes"])
