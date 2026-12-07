import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from bwd.kernel.models.kb import KbSnapshot

pytestmark = pytest.mark.anyio
API = "/api/v1/kb/"
REVIEWER = {"x-bwd-user": "reviewer"}
ALPHA = "bwd-kb-alpha"


@pytest.mark.parametrize("flag", [{"status": "deprecated"}, {"ai_access": False}])
async def test_active_switch_removes_from_all_tools_and_inline(client, kb, repos, engine, flag):
    old = kb.build(repos.heads).snapshot_id
    path = repos.change(ALPHA, "PIT-0001", **flag)
    new = kb.build({ALPHA: repos.commit(ALPHA)}).snapshot_id
    target = f"{ALPHA}:PIT-0001"
    parent = f"{ALPHA}:CASE-0001"
    directory = str(path.parent.relative_to(repos.root / ALPHA))
    count = 0
    for snap, visible in [(old, True), (new, False)]:
        with Session(engine) as db, db.begin():
            db.execute(update(KbSnapshot).values(is_active_release=False))
            db.execute(
                update(KbSnapshot)
                .where(KbSnapshot.snapshot_id == snap)
                .values(is_active_release=True)
            )

        async def call(tool, **params):
            nonlocal count
            count += 1
            return await client.post(
                API + "tools/" + tool,
                json={
                    "run_id": "switch",
                    "failure_object_key": str(count),
                    "product": "alpha",
                    **params,
                },
                headers=REVIEWER,
            )

        for tool, args in [
            ("ls", {"dir": directory}),
            ("grep", {"pattern": "id: PIT-0001", "dir": directory}),
            ("search", {"query": "PIT-0001", "node_type": "pitfall", "limit": 20}),
        ]:
            result = (await call(tool, **args)).json()
            assert result["snapshot_id"] == snap
            assert (target in [i["node_ref"] for i in result["items"]]) == visible
        assert (await call("read", node_ref=target)).status_code == (200 if visible else 404)
        assert (await call("graph", node_ref=target)).status_code == (200 if visible else 404)
        assert (target in (await call("read", node_ref=parent)).json()["inline_refs"]) == visible


async def test_human_reviewer_lifecycle_scoped_and_uncapped(client, kb, repos):
    for node, status in [("CASE-0001", "draft"), ("CASE-0002", "deprecated")]:
        repos.change(ALPHA, node, status=status, ai_access=False, access_scope="project:alpha/core")
    snap = kb.build({ALPHA: repos.commit(ALPHA)}).snapshot_id
    for status, node in [("draft", "CASE-0001"), ("deprecated", "CASE-0002")] * 3:
        params = {
            "product": "alpha",
            "project": "core",
            "query": "Java",
            "status": status,
            "ai_access": False,
            "snapshot_id": snap,
        }
        result = await client.post(API + "search", headers=REVIEWER, json=params)
        assert (
            result.status_code == 200 and result.json()["items"][0]["node_ref"] == f"{ALPHA}:{node}"
        )
        assert (await client.post(API + "search", json=params)).status_code == 403
        hidden = await client.post(
            API + "search", headers=REVIEWER, json={**params, "project": "web"}
        )
        assert hidden.json()["items"] == []
