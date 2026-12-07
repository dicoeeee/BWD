import json
from concurrent.futures import ThreadPoolExecutor

import pytest
import yaml
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from bwd.domains.kb._internal import indexer
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import NotFoundError
from bwd.kernel.models.kb import KbBlob, KbBlobEdge, KbSnapshot, KbSnapshotBlob, KbVocabSnapshot
from bwd.kernel.models.workbench import ProblemPattern
from bwd.kernel.settings import ROOT

SHARED, ALPHA, BETA = ("bwd-kb-shared", "bwd-kb-alpha", "bwd-kb-beta")


def edges(graph):
    return {(e.src_ref, e.edge_type, e.dst_ref) for e in graph.edges}


def test_01_shared_blob_resolves_relative_edges_per_declaring_repository(kb, repos, caller, engine):
    repos.file(ALPHA, "CASE-0001").write_bytes(repos.file(SHARED, "CASE-0001").read_bytes())
    repos.commit(ALPHA)
    snapshot = kb.build(repos.heads).snapshot_id
    versions = set()
    for repo in (ALPHA, SHARED):
        item = kb.item(caller, repo, "CASE-0001", snapshot)
        versions.add(item.blob_sha)
        assert {
            dst
            for src, kind, dst in edges(item.graph)
            if src == item.node_ref and kind == "HAS_PITFALL"
        } == {f"{repo}:PIT-0001"}
    with Session(engine) as db:
        blobs = db.scalars(select(KbBlob).where(KbBlob.blob_sha.in_(versions))).all()
        assert len(versions) == len(blobs) == 1
        assert len(blobs[0].summary_embedding) == 512
        assert blobs[0].fts_tsv


def test_02_rename_and_delete_are_snapshot_local(kb, repos, caller):
    old_sha = repos.heads[ALPHA]
    old = kb.build(repos.heads).snapshot_id
    path = repos.file(ALPHA, "CASE-0001")
    path.rename(path.with_name("toolchain-compatibility.md"))
    repos.file(ALPHA, "CASE-0002").unlink()
    new = kb.build({ALPHA: repos.commit(ALPHA)}).snapshot_id
    before = kb.item(caller, ALPHA, "CASE-0001", old)
    after = kb.item(caller, ALPHA, "CASE-0001", new)
    assert before.file_path != after.file_path and before.blob_sha == after.blob_sha
    assert kb.item(caller, ALPHA, "CASE-0002", old).node_id == "CASE-0002"
    with pytest.raises(NotFoundError):
        kb.item(caller, ALPHA, "CASE-0002", new)
    assert "rename to " + after.file_path in kb.diff(
        caller, ALPHA, "CASE-0001", old_sha, repos.heads[ALPHA]
    )
    assert "+++ /dev/null" in kb.diff(caller, ALPHA, "CASE-0002", old_sha, repos.heads[ALPHA])


def test_03_removed_declaration_and_vocab_replay_pinned_commits(kb, repos, caller):
    repos.links(
        SHARED, [{"src_ref": "CASE-0001", "edge_type": "CONFLICTS_WITH", "dst_ref": "CASE-0002"}]
    )
    repos.commit(SHARED)
    old = kb.build(repos.heads).snapshot_id
    repos.links(SHARED, [])
    path = repos.root / SHARED / "_meta/tech_entities.yaml"
    path.write_text(path.read_text().replace("name: Maven 3.8+", "name: Maven 新名称"))
    new = kb.build({SHARED: repos.commit(SHARED)}).snapshot_id
    conflict = (f"{SHARED}:CASE-0001", "CONFLICTS_WITH", f"{SHARED}:CASE-0002")
    for node in ("CASE-0001", "CASE-0002"):
        assert (
            kb.item(caller, SHARED, node, old).blob_sha
            == kb.item(caller, SHARED, node, new).blob_sha
        )
    for snapshot, present, title in [(new, False, "Maven 新名称"), (old, True, "Maven 3.8+")]:
        graph = kb.graph(caller, snapshot, "shared:CASE-0001")
        assert (conflict in edges(graph)) is present
        assert {n.node_ref: n.title for n in graph.nodes}["vocab:tech:maven:3.8+"] == title


def test_04_same_local_id_keeps_distinct_node_refs_and_bodies(kb, repos, caller):
    snapshot = kb.build(repos.heads).snapshot_id
    items = [kb.item(caller, r, "CASE-0001", snapshot) for r in (ALPHA, SHARED)]
    assert len({it.node_ref for it in items}) == len({it.markdown for it in items}) == 2
    with pytest.raises(NotFoundError):
        kb.item(caller, BETA, "CASE-0001", snapshot)


def test_05_concurrent_builds_partial_commits_and_pattern_siblings(kb, repos, caller, engine):
    with ThreadPoolExecutor(2) as pool:
        both = list(pool.map(kb.build, [repos.heads, dict(reversed(repos.heads.items()))]))
    assert both[0].snapshot_id == both[1].snapshot_id
    old = both[0].snapshot_id
    for repo in (ALPHA, BETA):
        repos.change(repo, "CASE-0001", pattern_id="PAT-NEW", title=f"updated {repo}")

    def publish(repo):
        return kb.build({repo: repos.commit(repo)})

    with ThreadPoolExecutor(2) as pool:
        updates = list(pool.map(publish, [ALPHA, BETA]))
    latest = next(s for s in updates if s.parent_snapshot_id != old)
    assert {r: v.commit_sha for r, v in latest.repo_commits.items()} == repos.heads
    all_products = TrustedCallerIdentity(user_id="both", allowed_products={"alpha", "beta"})
    graph = kb.graph(all_products, latest.snapshot_id, f"{ALPHA}:CASE-0001", hops=2)
    assert (f"{BETA}:CASE-0001", "INSTANCE_OF", "pat:PAT-NEW") in edges(graph)
    with Session(engine) as db, db.begin():
        patterns = json.loads((ROOT / "fixtures/ba_and_mr_samples/patterns.json").read_bytes())
        db.add_all([ProblemPattern(**row) for row in patterns])
        db.flush()
        db.get(ProblemPattern, "PAT-DEMO-002").merged_into_pattern_id = "PAT-DEMO-003"
    replay = kb.graph(caller, old, f"{ALPHA}:CASE-0001")
    assert {e.dst_ref for e in replay.edges if e.edge_type == "INSTANCE_OF"} == {"pat:PAT-DEMO-002"}
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(KbSnapshot)) == 3
        assert not db.scalar(select(func.bool_or(KbSnapshot.is_active_release)))


def test_05_failed_build_rolls_back_members_and_retries_same_digest(kb, repos, engine):
    observed = []

    def interrupt(conn, cursor, statement, params, context, many):
        if statement.startswith("INSERT INTO kb_snapshot_blobs "):
            assert conn.exec_driver_sql("SELECT count(*) FROM kb_blobs").scalar_one() > 0
            with Session(engine) as reader:
                observed.append(reader.scalars(select(KbSnapshot.build_status)).one())
                assert reader.scalar(select(func.count()).select_from(KbSnapshotBlob)) == 0
            if len(observed) == 1:
                raise OSError("interrupted after indexing content")

    event.listen(engine, "before_cursor_execute", interrupt)
    try:
        with pytest.raises(OSError, match="interrupted after indexing content"):
            kb.build(repos.heads)
        with Session(engine) as db:
            row = db.scalars(select(KbSnapshot)).one()
            snapshot = row.snapshot_id
            assert row.build_status == "failed"
            for table in (KbSnapshotBlob, KbBlob, KbBlobEdge, KbVocabSnapshot):
                assert db.scalar(select(func.count()).select_from(table)) == 0
        retry = kb.build(repos.heads)
    finally:
        event.remove(engine, "before_cursor_execute", interrupt)
    assert observed == ["building", "building"]
    assert retry.snapshot_id == snapshot and retry.build_status == "ready"
    with Session(engine) as db:
        assert db.get(KbSnapshot, snapshot).build_error is None
        assert db.scalar(select(func.count()).select_from(KbSnapshotBlob)) == 49


def test_05_indexer_upgrade_keeps_blob_edges_and_digest_versioned(kb, repos, engine, caller):
    first = kb.build(repos.heads)
    next_version = indexer.build(
        engine, repos.host, tuple(repos.heads), repos.heads, version="v2-test"
    )
    assert next_version.snapshot_id != first.snapshot_id
    for snapshot in (first, next_version):
        item = kb.item(caller, SHARED, "CASE-0001", snapshot.snapshot_id)
        assert len(item.graph.edges) == len(edges(item.graph))
        assert item.frontmatter["pattern_id"] == "PAT-DEMO-001"
    with Session(engine) as db:
        assert set(
            db.scalars(select(KbBlob.indexer_version).where(KbBlob.blob_sha == item.blob_sha))
        ) == {
            first.repo_commits[SHARED].indexer_version,
            "v2-test",
        }


def test_06_private_declaration_filtered_for_graph_search_expansion_and_read(kb, repos, caller):
    for node in ("CASE-0001", "CASE-0002"):
        repos.change(ALPHA, node, access_scope="internal-public")
    declaration = {"src_ref": "CASE-0001", "edge_type": "CONFLICTS_WITH", "dst_ref": "CASE-0002"}
    repos.links(ALPHA, [declaration], access_scope="project:alpha/payments")
    snapshot = kb.build({ALPHA: repos.commit(ALPHA)}).snapshot_id
    center = f"{ALPHA}:CASE-0001"
    conflict = (center, "CONFLICTS_WITH", f"{ALPHA}:CASE-0002")
    authorized = caller.model_copy(update={"allowed_projects": frozenset({"payments"})})
    for who, visible in ((caller, False), (authorized, True)):
        for graph in [
            kb.graph(who, snapshot, center),
            kb.expand_search(who, snapshot, [center], hops=1),
            kb.item(who, ALPHA, "CASE-0001", snapshot).graph,
        ]:
            assert (conflict in edges(graph)) is visible


@pytest.mark.parametrize("flags", [{"ai_access": False}, {"status": "draft"}])
def test_06_declaring_status_and_ai_access_hide_public_endpoints(kb, repos, caller, flags):
    path = repos.root / SHARED / "relations/cross_links.yaml"
    data = yaml.safe_load(path.read_text())
    repos.links(SHARED, data["edges"], **flags)
    snapshot = kb.build({SHARED: repos.commit(SHARED)}).snapshot_id
    graph = kb.graph(caller, snapshot, "shared:KNW-0001")
    assert not any(e.edge_type == "CONFLICTS_WITH" for e in graph.edges)


def test_06_public_declaration_in_untrusted_repo_cannot_link_two_shared_cases(kb, repos, caller):
    declaration = {
        "src_ref": "shared:CASE-0001",
        "edge_type": "CONFLICTS_WITH",
        "dst_ref": "shared:CASE-0002",
    }
    repos.links(BETA, [declaration], access_scope="internal-public")
    snapshot = kb.build({BETA: repos.commit(BETA)}).snapshot_id
    conflict = (f"{SHARED}:CASE-0001", "CONFLICTS_WITH", f"{SHARED}:CASE-0002")
    beta = TrustedCallerIdentity(user_id="beta", allowed_products={"beta"})
    assert conflict in edges(kb.graph(beta, snapshot, "shared:CASE-0001"))
    assert conflict not in edges(kb.graph(caller, snapshot, "shared:CASE-0001"))


def test_06_source_and_destination_permissions_apply_in_both_directions(kb, repos, caller):
    repos.change(ALPHA, "CASE-0002", access_scope="project:alpha/payments")
    repos.links(
        ALPHA,
        [{"src_ref": "CASE-0001", "edge_type": "SUPERSEDES", "dst_ref": "CASE-0002"}],
        access_scope="internal-public",
    )
    snapshot = kb.build({ALPHA: repos.commit(ALPHA)}).snapshot_id
    target = f"{ALPHA}:CASE-0002"
    visible = kb.graph(caller, snapshot, f"{ALPHA}:CASE-0001")
    assert target not in {n.node_ref for n in visible.nodes}
    # Reverse traversal of CASE-0002's own GUIDED_BY declaration cannot expose the private case.
    reverse = kb.graph(caller, snapshot, f"{ALPHA}:KNW-0002")
    assert target not in {n.node_ref for n in reverse.nodes}
    with pytest.raises(NotFoundError):
        kb.graph(caller, snapshot, target)


def test_07_provenance_is_metadata_and_ontology_is_closed(kb, repos, caller, engine):
    provenance = {"type": "wiki", "page_id": "42"}
    repos.change(SHARED, "CASE-0001", derived_from=provenance)
    snapshot = kb.build({SHARED: repos.commit(SHARED)}).snapshot_id
    item = kb.item(caller, SHARED, "CASE-0001", snapshot)
    assert item.frontmatter["derived_from"] == provenance
    with Session(engine) as db:
        assert set(db.scalars(select(KbBlobEdge.edge_type).distinct())) == {
            "INSTANCE_OF",
            "HAS_PITFALL",
            "GUIDED_BY",
            "INVOLVES_TECH",
            "BELONGS_TO_CATEGORY",
            "SCOPED_TO",
            "CONFLICTS_WITH",
            "SUPERSEDES",
        }
