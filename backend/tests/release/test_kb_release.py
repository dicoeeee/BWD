from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from kb_fixtures import ALPHA, kb, repos
from release_support import API, REVIEW, active, checked, refs
from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.adapters.mock.platform_a import PlatformAMock
from bwd.apps import bootstrap
from bwd.apps.api.main import create_app
from bwd.domains.kb.facade import BatchRequest, Decision
from bwd.kernel.models import KbWikiMigration, Release
from bwd.kernel.settings import Settings
from bwd.kernel.skills import DEFAULT_SKILL

__all__ = ["repos", "kb"]


@pytest.fixture
def cold(demo_targets, kb, repos):
    settings = Settings(demo_git_dir=repos.root)
    who = bootstrap.build_auth(settings).resolve_caller(REVIEW)
    migrations = bootstrap.build_migrations(settings, kb)
    batch = migrations.create(who, BatchRequest(product="alpha"))
    migrations.populate(batch.batch_id)
    row = migrations.list_rows(who, batch.batch_id)[0]
    applied = migrations.decide(
        who, row.migration_id, Decision(decision="approve", expected_blob_sha=None)
    )
    snap = kb.build(repos.heads | {ALPHA: applied.last_applied_commit})
    body = dict(
        release_kind="kb_cold_start",
        target_snapshot_id=snap.snapshot_id,
        expected_old_snapshot_id=None,
        wiki_batch_id=batch.batch_id,
        is_kb_only=True,
    )
    with (
        patch.object(PlatformAMock, "get_active_version", side_effect=AssertionError),
        patch.object(PlatformAMock, "upload_and_activate", side_effect=AssertionError),
        patch.object(PlatformAMock, "rollback_to_version", side_effect=AssertionError),
        TestClient(create_app(settings), headers=REVIEW) as client,
    ):
        yield client, body, applied


def test_cold_and_disable(cold, kb, engine, repos):
    client, body, row = cold
    initial = refs(engine, DEFAULT_SKILL)
    assert client.post(API, json=body | {"target_skill_version": "v2"}).status_code in (409, 422)
    with Session(engine) as db, db.begin():
        db.get_one(KbWikiMigration, row.migration_id).last_applied_commit = None
    assert client.post(API, json=body).status_code == 409 and active(engine) is None
    with Session(engine) as db, db.begin():
        db.get_one(KbWikiMigration, row.migration_id).last_applied_commit = row.last_applied_commit
    first = checked(client.post(API, json=body), "kb_cold_start")
    assert first["status"] == "completed" and first["activated_at"] and first["is_kb_only"]
    assert client.post(f"{API}/{first['release_id']}/rollback", json={}).status_code == 409
    tree = kb.git.read_tree(ALPHA, row.last_applied_commit)
    path, source = next((p, b) for p, b in tree.items() if p.endswith("PIT-0001.md"))
    text = source.content.decode().replace("ai_access: true", "ai_access: false")
    assert text != source.content.decode()

    def revision(content):
        receipt = kb.git.commit_candidate_edit(
            ALPHA, row.target_branch, path, content, source.blob_sha, "Disable pitfall"
        )
        return kb.build({ALPHA: receipt.commit_sha}).snapshot_id

    target = revision(text)
    request = dict(
        release_kind="kb_emergency_disable",
        disabled_nodes=[ALPHA + ":PIT-0001"],
        target_snapshot_id=target,
        expected_old_snapshot_id=body["target_snapshot_id"],
    )
    assert (
        client.post(API, json=request | {"disabled_nodes": ["bwd-kb-beta:PIT-0001"]}).status_code
        == 409
    )
    second = checked(client.post(API, json=request), "kb_emergency_disable")
    assert second["status"] == "completed" and active(engine) == target
    smoke = second["precondition_receipt_json"]["smoke"]
    assert set(smoke["tools"]) == {"ls", "grep", "search", "read", "graph"}
    assert smoke["snapshot_id"] == target and smoke["elapsed_ms"] <= 30000
    back = checked(client.post(f"{API}/{second['release_id']}/rollback", json={}), "rollback")
    assert back["rolled_back_to_release_id"] == first["release_id"]
    assert active(engine) == first["target_snapshot_id"] and refs(engine, DEFAULT_SKILL) == initial


def test_pending_kb_resume(cold, engine):
    from bwd.domains.release.facade import Releases

    client, body, _ = cold
    with patch.object(Releases, "_drive", side_effect=RuntimeError), pytest.raises(RuntimeError):
        client.post(API, json=body)
    assert active(engine) is None
    with Session(engine) as db:
        key = db.scalars(select(Release.release_id).where(Release.status == "pending")).one()
    assert checked(client.post(f"{API}/{key}/resume"))["status"] == "completed"
    assert active(engine) == body["target_snapshot_id"]


@pytest.mark.parametrize("extra", ["body", "links", "vocab"])
def test_disable_rejects_unrelated_changes(cold, kb, engine, extra):
    from kb_fixtures import SHARED

    client, body, row = cold
    first = checked(client.post(API, json=body))
    tree = kb.git.read_tree(ALPHA, row.last_applied_commit)
    path, source = next((p, b) for p, b in tree.items() if p.endswith("PIT-0001.md"))
    text = source.content.decode().replace("ai_access: true", "ai_access: false")
    if extra == "body":
        text += "\nextra\n"
    receipt = kb.git.commit_candidate_edit(
        ALPHA, row.target_branch, path, text, source.blob_sha, "disable"
    )
    pins = {ALPHA: receipt.commit_sha}
    if extra != "body":
        shared = kb.git.resolve_commit(SHARED, "main")
        path = "relations/cross_links.yaml" if extra == "links" else "_meta/categories.yaml"
        file = kb.git.read_tree(SHARED, shared)[path]
        pins[SHARED] = kb.git.commit_candidate_edit(
            SHARED,
            "edit",
            path,
            file.content.decode() + "\n# changed\n",
            file.blob_sha,
            "alter snapshot",
        ).commit_sha
    snap = kb.build(pins)
    resp = client.post(
        API,
        json=dict(
            release_kind="kb_emergency_disable",
            disabled_nodes=[ALPHA + ":PIT-0001"],
            target_snapshot_id=snap.snapshot_id,
            expected_old_snapshot_id=first["target_snapshot_id"],
        ),
    )
    assert resp.status_code == 409 and active(engine) == first["target_snapshot_id"]


def test_resume_unexpected_kb(cold, kb, engine, repos):
    from bwd.domains.release.facade import Releases
    from bwd.kernel.models import KbSnapshot

    client, body, _ = cold
    with patch.object(Releases, "_drive", side_effect=RuntimeError), pytest.raises(RuntimeError):
        client.post(API, json=body)
    foreign = kb.build(repos.heads).snapshot_id
    with Session(engine) as db, db.begin():
        db.get_one(KbSnapshot, foreign).is_active_release = True
        key = db.scalars(select(Release.release_id).where(Release.status == "pending")).one()
    result = checked(client.post(f"{API}/{key}/resume"))
    assert result["status"] == "PENDING_MANUAL_CONFIRM" and active(engine) == foreign


def test_pure_rollback_uses_standard_predecessor(cold, kb, engine):
    from datetime import UTC, datetime

    from sqlalchemy import update

    from bwd.kernel.models import KbSnapshot

    client, body, row = cold
    first = checked(client.post(API, json=body))
    tree = kb.git.read_tree(ALPHA, row.last_applied_commit)
    path, source = next((p, b) for p, b in tree.items() if p.endswith("PIT-0001.md"))
    interim = source.content.decode() + "\nAdd context.\n"
    edit = kb.git.commit_candidate_edit(
        ALPHA, row.target_branch, path, interim, source.blob_sha, "context"
    )
    standard = kb.build({ALPHA: edit.commit_sha}).snapshot_id
    with Session(engine) as db, db.begin():
        db.execute(update(KbSnapshot).values(is_active_release=False))
        db.get_one(KbSnapshot, standard).is_active_release = True
        db.add(
            Release(
                release_id="kb-via-standard",
                skill_id=DEFAULT_SKILL,
                release_kind="standard",
                status="completed",
                created_by="reviewer",
                expected_old_snapshot_id=first["target_snapshot_id"],
                target_snapshot_id=standard,
                activated_at=datetime.now(UTC),
                precondition_receipt_json={"kb_changed": True},
            )
        )
    disabled = kb.git.commit_candidate_edit(
        ALPHA,
        row.target_branch,
        path,
        interim.replace("ai_access: true", "ai_access: false"),
        edit.blob_sha,
        "disable",
    )
    target = kb.build({ALPHA: disabled.commit_sha}).snapshot_id
    request = dict(
        release_kind="kb_emergency_disable",
        disabled_nodes=[ALPHA + ":PIT-0001"],
        expected_old_snapshot_id=standard,
        target_snapshot_id=target,
    )
    second = checked(client.post(API, json=request))
    back = checked(client.post(f"{API}/{second['release_id']}/rollback"), "kb-predecessor")
    assert back["rolled_back_to_release_id"] == "kb-via-standard"
    assert back["skill_id"] is None and active(engine) == standard


def test_web_disable_after_wiki_cold_start(cold, kb, engine, repos, monkeypatch):
    client, body, wiki = cold
    live = checked(client.post(API, json=body))["target_snapshot_id"]
    # The human KB routes must use the disposable release database too.
    monkeypatch.setattr(bootstrap, "build_kb", lambda settings, **kwargs: kb)
    snapshots = "/api/v1/kb/snapshots"
    online = next(s for s in checked(client.get(snapshots)) if s["is_active_release"])
    pins = {repo: pin["commit_sha"] for repo, pin in online["repo_commits"].items()}
    assert pins[ALPHA] == wiki.last_applied_commit != repos.heads[ALPHA]
    path = f"/api/v1/kb/items/{ALPHA}/PIT-0001"
    item = checked(client.get(path, params={"snapshot_id": live}))
    edit = dict(
        snapshot_id=live,
        branch="candidate/disable-web",
        expected_blob_sha=item["blob_sha"],
        markdown=item["markdown"].replace("ai_access: true", "ai_access: false"),
    )
    sha = checked(client.put(path, json=edit))["commit_sha"]
    target = checked(client.post(snapshots + "/build", json={"repo_commits": pins | {ALPHA: sha}}))
    request = dict(
        release_kind="kb_emergency_disable",
        expected_old_snapshot_id=live,
        target_snapshot_id=target["snapshot_id"],
        disabled_nodes=[ALPHA + ":PIT-0001"],
    )
    before = kb.git.read_tree(ALPHA, pins[ALPHA])
    after = kb.git.read_tree(ALPHA, sha)
    delta = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
    response = client.post(API, json=request)
    assert delta == {item["file_path"]}, (delta, response.status_code, response.text)
    assert kb.git.resolve_commit(ALPHA, sha + "^") == pins[ALPHA]
    assert after[wiki.target_file_path] == before[wiki.target_file_path]
    assert after[item["file_path"]].content.decode() == edit["markdown"]
    assert checked(response)["status"] == "completed" and active(engine) == target["snapshot_id"]
    stale = client.put(path, json=edit | {"branch": "candidate/disable-stale"})
    assert stale.status_code == 409
