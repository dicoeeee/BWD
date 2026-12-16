"""Ticket 14: human routes use the same scoped data without Agent accounting."""

import pytest
from kb_fixtures import ALPHA, BETA, SHARED
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from workbench_fixtures import pattern

from bwd.apps import bootstrap
from bwd.kernel.models import KbSnapshot, KbUsageLog, Skill
from bwd.kernel.settings import Settings

pytestmark = pytest.mark.anyio
API = "/api/v1/kb"
REVIEW = {"x-bwd-user": "reviewer"}


async def test_web_graph_preserves_declarations_and_narrowed_survivor(client, kb, repos):
    links = [
        dict(src_ref="CASE-0001", dst_ref="shared:CASE-0001", edge_type=kind)
        for kind in ("CONFLICTS_WITH", "SUPERSEDES")
    ]
    repos.links(ALPHA, links)
    snap = kb.build({ALPHA: repos.commit(ALPHA)})
    with Session(kb.engine) as db, db.begin():
        survivor = pattern(db, "PAT-ROOT")
        survivor.title, survivor.occurrences_4w = "合并后", 13
        db.flush()
        alias = pattern(db, "PAT-DEMO-002")
        alias.merged_into_pattern_id = survivor.pattern_id
        db.flush()
        db.get_one(Skill, alias.skill_id).access_scope = "project:alpha/core"
    url = API + "/graph"
    body = dict(node_ref=ALPHA + ":CASE-0001", snapshot_id=snap.snapshot_id)
    first = await client.post(url, json=body)
    assert first.status_code == 200, first.text
    graph = first.json()
    nodes = {n["node_ref"]: n for n in graph["nodes"]}
    assert {body["node_ref"], SHARED + ":CASE-0001"} <= nodes.keys()
    assert "aliases" in nodes["vocab:tech:jdk:17"]
    live = nodes["pat:PAT-DEMO-002"]
    assert live["title"] == "合并后" and live["occurrences_4w"] == 13
    assert live["skill_id"] == "ci-self-healing" and live["status"]
    cross = [e for e in graph["edges"] if e["file_path"] == "relations/cross_links.yaml"]
    assert len({e["edge_id"] for e in cross}) == 2
    assert all(e["repo_id"] == ALPHA and len(e["blob_sha"]) == 40 for e in cross)
    assert (await client.post(url, json=body)).json() == graph
    hidden = (await client.post(url, json={**body, "project": "web"}, headers=REVIEW)).json()
    anchor = next(n for n in hidden["nodes"] if n["node_type"] == "problem_pattern")
    assert anchor["title"] == "PAT-DEMO-002" and anchor.get("skill_id") is None
    assert anchor.get("status") is None and anchor.get("occurrences_4w") is None
    assert (await client.post(url, json={**body, "product": "beta"})).status_code == 403
    assert (await client.post(url, json={**body, "skill_id": "other"})).status_code == 422
    assert (await client.post(url, json={**body, "hops": 3})).status_code == 422
    with Session(kb.engine) as db:
        assert not db.scalar(select(func.count()).select_from(KbUsageLog))


async def test_human_filters_and_agent_projection(client, kb, repos):
    repos.change(ALPHA, "PIT-0001", ai_access=False, status="deprecated")
    snap = kb.build({ALPHA: repos.commit(ALPHA)})
    query = {"snapshot_id": snap.snapshot_id}
    for repo, scope in ((ALPHA, "product"), (SHARED, "stack_family")) * 2:
        body = dict(query, repo_id=repo, scope=scope, query="编译", limit=20)
        response = await client.post(API + "/search", json=body, headers=REVIEW)
        assert response.status_code == 200, response.text
        cards = response.json()["items"]
        assert cards and all(c["node_ref"].startswith(repo + ":") for c in cards)
        assert all(c["scope"]["level"] == scope for c in cards)
    denied = await client.post(API + "/search", json=dict(body, repo_id=BETA))
    assert denied.json()["items"] == []
    item = API + "/items/" + ALPHA
    doc = (await client.get(item + "/CASE-0001", params=query, headers=REVIEW)).json()
    assert doc["markdown"] == repos.file(ALPHA, "CASE-0001").read_text()
    assert doc["agent_product"] == "alpha"
    assert "PIT-0001" in doc["markdown"] and "PIT-0001" not in doc["agent_markdown"]
    pit = (await client.get(item + "/PIT-0001", params=query, headers=REVIEW)).json()
    assert pit["agent_markdown"] is None
    with Session(kb.engine) as db:
        assert not db.scalar(select(func.count()).select_from(KbUsageLog))


async def test_wiki_scoped_git_detail(client, kb):
    url = API + "/wiki-migrations"
    batch = (await client.post(url + "/batches", json={"product": "alpha"}, headers=REVIEW)).json()
    service = bootstrap.build_migrations(Settings(), kb)
    service.populate(batch["batch_id"])
    row = (await client.get(url)).json()[0]
    path = url + "/" + row["migration_id"]
    original = await client.get(path, headers=REVIEW)
    assert original.status_code == 200
    assert original.json()["current_blob_sha"] is None
    assert "current_markdown" not in row
    assert (await client.get(path, headers={"x-bwd-user": "beta"})).status_code == 404
    text = row["draft_markdown"] + "\n人工修改"
    receipt = kb.git.commit_candidate_edit(
        ALPHA, "candidate/wiki", row["target_file_path"], text, None, "edit"
    )
    detail = (await client.get(path, headers=REVIEW)).json()
    assert detail["source_content"] == row["source_content"]
    assert detail["current_markdown"] == text and detail["current_commit"] == receipt.commit_sha
    assert detail["current_blob_sha"] == receipt.blob_sha and "-人工修改" in detail["diff"]
    kb.git.commit_candidate_edit(
        ALPHA,
        "candidate/wiki",
        row["target_file_path"],
        text.replace("product:alpha", "project:alpha/private"),
        receipt.blob_sha,
        "private",
    )
    assert (await client.get(path, headers=REVIEW)).status_code == 404


async def test_shared_preview_is_one_agent_read_while_human_graph_stays_global(client, kb, repos):
    pins = {}
    for repo in (ALPHA, BETA):
        repos.links(
            repo,
            [dict(src_ref="CASE-0001", dst_ref="shared:CASE-0001", edge_type="CONFLICTS_WITH")],
        )
        pins[repo] = repos.commit(repo)
    query = {"snapshot_id": kb.build(pins).snapshot_id}
    path = f"{API}/items/{SHARED}/CASE-0001"
    item = (await client.get(path, params=query, headers=REVIEW)).json()
    refs = {r + ":CASE-0001" for r in (ALPHA, BETA)}
    assert refs <= {n["node_ref"] for n in item["graph"]["nodes"]}
    assert not any(ref in item["agent_markdown"] for ref in refs)
    assert item["agent_product"] is None
    assert (await client.get(path, params=dict(query, product="beta"))).status_code == 403
    for product in ("alpha", "beta", "gamma"):
        view = await client.get(path, params=dict(query, product=product), headers=REVIEW)
        scoped = view.json()
        assert scoped["markdown"] == item["markdown"] and scoped["agent_product"] == product
        actual = await client.post(
            API + "/tools/read",
            headers=REVIEW,
            json=dict(
                query,
                product=product,
                node_ref=item["node_ref"],
                run_id="web-preview",
                failure_object_key=product,
            ),
        )
        assert actual.status_code == 200, actual.text
        assert scoped["agent_markdown"] == actual.json()["rendered_markdown"]
        assert (scoped["agent_markdown"] == item["agent_markdown"]) == (product == "gamma")
    with Session(kb.engine) as db:
        assert db.scalar(select(func.count()).select_from(KbUsageLog)) == 3


async def test_emergency_disable_eligibility_is_independent_of_preview(client, kb, repos, caller):
    repos.change(SHARED, "PIT-0005", access_scope="product:alpha")
    repos.change(SHARED, "PIT-0004", status="needs_review")
    repos.change(SHARED, "PIT-0003", status="draft")
    repos.change(SHARED, "PIT-0002", status="deprecated")
    repos.change(SHARED, "PIT-0001", ai_access=False)
    snap = kb.build({SHARED: repos.commit(SHARED)})
    path = f"{API}/items/{SHARED}/PIT-0005"
    candidate = await client.get(path, params={"snapshot_id": snap.snapshot_id}, headers=REVIEW)
    assert candidate.status_code == 200
    with Session(kb.engine) as db, db.begin():
        db.get_one(KbSnapshot, snap.snapshot_id).is_active_release = True

    item = (await client.get(path, headers=REVIEW)).json()
    assert item["agent_markdown"] is None
    assert item["can_prepare_emergency_disable"] is True
    assert candidate.json()["can_prepare_emergency_disable"] is False
    alpha = (await client.get(path, params={"product": "alpha"}, headers=REVIEW)).json()
    assert alpha["agent_markdown"] and alpha["can_prepare_emergency_disable"] is True
    assert (await client.get(path, headers={"x-bwd-user": "beta"})).status_code == 404
    reader = (await client.get(path)).json()
    assert reader["agent_markdown"] and not reader["can_prepare_emergency_disable"]
    restricted = caller.model_copy(update={"is_bwd_reviewer": True})
    assert not kb.item(restricted, SHARED, "PIT-0005", None).can_prepare_emergency_disable
    for node in ("PIT-0004", "PIT-0003", "PIT-0002", "PIT-0001"):
        detail = await client.get(f"{API}/items/{SHARED}/{node}", headers=REVIEW)
        assert detail.json()["can_prepare_emergency_disable"] is (node == "PIT-0004")
