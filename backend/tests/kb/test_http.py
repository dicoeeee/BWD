import pytest

SHARED = "bwd-kb-shared"
ALPHA = "bwd-kb-alpha"
API = "/api/v1/kb"
pytestmark = pytest.mark.anyio


async def test_07_scoped_http_build_detail_edit_diff_and_stale_conflict(client, repos):
    reviewer = {"x-bwd-user": "reviewer"}
    build = f"{API}/snapshots/build"
    assert (await client.post(build, json={})).status_code == 403
    activation = await client.post(build, json={"is_active_release": True}, headers=reviewer)
    assert activation.status_code == 422
    result = await client.post(build, json={"repo_commits": repos.heads}, headers=reviewer)
    assert result.status_code == 200, result.text
    view = result.json()
    assert view["build_status"] == "ready" and not view["is_active_release"]
    query = {"snapshot_id": view["snapshot_id"]}
    listed = (await client.get(f"{API}/snapshots")).json()
    assert set(listed[0]["repo_commits"]) == {SHARED, ALPHA}
    path = f"{API}/items/{ALPHA}/CASE-0001"
    original = (await client.get(path, params=query)).json()
    assert (await client.get(path)).status_code == 404  # no release yet
    assert (await client.get(path, params={**query, "project": "payments"})).status_code == 403
    assert (await client.get(path.replace(ALPHA, "bwd-kb-beta"), params=query)).status_code == 404
    content = original["markdown"] + "\n版本修订\n"
    edit = {**query, "markdown": content, "expected_blob_sha": original["blob_sha"]}
    assert (await client.put(path, json={**edit, "branch": "main"})).status_code == 422
    invalid = await client.put(
        path, json={**edit, "markdown": content + "password: fixture-secret"}
    )
    assert invalid.status_code == 422 and "fixture-secret" not in invalid.text
    saved = await client.put(path, json=edit)
    assert saved.status_code == 200, saved.text
    conflict = await client.put(path, json=edit)
    assert conflict.status_code == 409 and conflict.json()["code"] == "GIT_CONFLICT"
    sha = saved.json()["commit_sha"]
    assert original == (await client.get(path, params=query)).json()
    assert repos.host.resolve_commit(ALPHA, "main") == repos.heads[ALPHA]
    diff = await client.get(path + "/diff", params={"from_sha": repos.heads[ALPHA], "to_sha": sha})
    assert diff.status_code == 200 and "+版本修订" in diff.json()["diff"]
    private = content.replace("product:alpha", "project:alpha/payments")
    denied = repos.host.commit_candidate_edit(
        ALPHA, "private", original["file_path"], private, original["blob_sha"], "private"
    )
    for first, last in [(denied.commit_sha, sha), (sha, denied.commit_sha)]:
        response = await client.get(path + "/diff", params={"from_sha": first, "to_sha": last})
        assert response.status_code == 404 and "版本修订" not in response.text


async def test_scoped_sanitized_promotion_stages_only_public_document(client, repos, kb):
    snapshot = kb.build(repos.heads).snapshot_id
    url = f"{API}/items/{ALPHA}/CASE-0001/promote"
    private = repos.file(ALPHA, "CASE-0001").read_text()
    rejected = await client.post(url, json={"snapshot_id": snapshot, "markdown": private})
    assert rejected.status_code == 422
    public = repos.file(SHARED, "CASE-0001").read_text().split("source_lineage_id:")[0]
    public = public.replace("CASE-0001", "CASE-PROMOTED") + "---\n通用镜像检查步骤\n"
    public = public.replace("owner: bwd-shared\n", "")
    named = await client.post(
        url, json={"snapshot_id": snapshot, "markdown": public + "alpha/core"}
    )
    assert named.status_code == 422
    response = await client.post(url, json={"snapshot_id": snapshot, "markdown": public})
    assert response.status_code == 200, response.text
    pr = response.json()
    assert pr["source_repo_id"] == ALPHA
    assert pr["target_repo_id"] == SHARED
    assert repos.host.resolve_commit(SHARED, "main") == repos.heads[SHARED]
    assert repos.host.resolve_commit(ALPHA, pr["source_commit_sha"] + "^") == repos.heads[SHARED]
    tree = repos.host.read_tree(ALPHA, pr["source_commit_sha"])
    base = repos.host.read_tree(SHARED, repos.heads[SHARED])
    assert [p for p in tree if tree[p] != base.get(p)] == [
        "cases/build/dependency-resolution/CASE-PROMOTED.md"
    ]


async def test_candidate_disable_rechecks_visibility_without_switching_a_release(client, kb, repos):
    old = kb.build(repos.heads).snapshot_id
    path = f"{API}/items/{ALPHA}/CASE-0001"
    item = (await client.get(path, params={"snapshot_id": old})).json()
    change = await client.put(
        path,
        json={
            "snapshot_id": old,
            "expected_blob_sha": item["blob_sha"],
            "markdown": item["markdown"].replace("ai_access: true", "ai_access: false"),
        },
    )
    assert change.status_code == 200
    new = kb.build({ALPHA: change.json()["commit_sha"]})
    assert new.snapshot_type == "candidate" and not new.is_active_release
    assert (await client.get(path, params={"snapshot_id": old})).status_code == 200
    assert (await client.get(path, params={"snapshot_id": new.snapshot_id})).status_code == 404
    managed = await client.get(
        path, params={"snapshot_id": new.snapshot_id}, headers={"x-bwd-user": "reviewer"}
    )
    assert managed.status_code == 200 and managed.json()["graph"]["edges"] == []
