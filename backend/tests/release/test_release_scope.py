"""Admit only the approved Git delta and scope the durable evidence on every read."""

import json
from unittest.mock import patch

import pytest
from kb_fixtures import ALPHA, BETA, SHARED, kb, repos
from release_support import API, REVIEW, active, checked, evidence
from sqlalchemy.orm import Session
from test_kb_release import cold

from bwd.adapters.mock.auth import MockHeaderAuth
from bwd.apps import bootstrap
from bwd.domains.kb.facade import BatchRequest, Decision
from bwd.kernel.models import ReleaseAuditEvent
from bwd.kernel.settings import Settings

__all__ = ["cold", "kb", "repos"]


def edit(kb, repo, pin, suffix, transform, branch="revision"):
    tree = kb.git.read_tree(repo, pin)
    path, source = next((p, b) for p, b in tree.items() if p.endswith(suffix))
    text = source.content.decode()
    changed = transform(text)
    assert changed != text
    return kb.git.commit_candidate_edit(
        repo, branch, path, changed, source.blob_sha, "revision"
    ).commit_sha


def read_both(client, key, user):
    headers = {"x-bwd-user": user}
    listing = checked(client.get(API, headers=headers))
    detail = checked(client.get(f"{API}/{key}", headers=headers))
    assert next(r for r in listing if r["release_id"] == key) == detail
    return detail


def test_scope_wiki_release_and_audit(cold, engine, repos):
    client, body, applied = cold
    release = checked(client.post(API, json=body))
    key = release["release_id"]
    proof = release["precondition_receipt_json"]
    details = {
        "wiki_batch_id": body["wiki_batch_id"],
        "files": proof["files"],
        "git_ci": proof["git_ci"],
    }
    with Session(engine) as db, db.begin():
        db.add(
            ReleaseAuditEvent(
                release_id=key, event_type="completed", detail_json={"nested": details}
            )
        )
    alpha = read_both(client, key, "alpha")
    beta = read_both(client, key, "beta")
    visible = details | {"git_ci": alpha["precondition_receipt_json"]["git_ci"]}
    assert alpha["audit_events"][-1]["detail_json"] == {"nested": visible}
    assert alpha["precondition_receipt_json"]["files"] == proof["files"]
    assert beta["status"] == "completed" and beta["release_id"] == key
    hidden = (
        body["wiki_batch_id"],
        applied.target_file_path,
        applied.last_applied_commit,
        applied.last_applied_blob_sha,
        ALPHA,
    )
    assert all(value in json.dumps(alpha) for value in hidden)
    assert all(value not in json.dumps(beta) for value in hidden)
    assert repos.heads[BETA] not in json.dumps(alpha)
    assert read_both(client, key, "reviewer")["precondition_receipt_json"] == proof
    evidence("wiki-visibility", alpha=alpha, beta=beta)


def disable_body(body, target, ref):
    return dict(
        release_kind="kb_emergency_disable",
        target_snapshot_id=target,
        expected_old_snapshot_id=body["target_snapshot_id"],
        disabled_nodes=[ref],
    )


def disable(text):
    return text.replace("ai_access: true", "ai_access: false")


def test_project_restricted_node_and_audit(cold, kb, engine):
    client, body, applied = cold
    checked(client.post(API, json=body))
    sha = edit(
        kb, ALPHA, applied.last_applied_commit, "CASE-0005.md", disable, applied.target_branch
    )
    target = kb.build({ALPHA: sha}).snapshot_id
    ref = ALPHA + ":CASE-0005"
    release = checked(client.post(API, json=disable_body(body, target, ref)))
    key = release["release_id"]
    with Session(engine) as db, db.begin():
        db.add(
            ReleaseAuditEvent(
                release_id=key, event_type="completed", detail_json={"changed": [ref, sha]}
            )
        )
    full = read_both(client, key, "alpha")
    restricted = (
        MockHeaderAuth()
        .resolve_caller({"x-bwd-user": "alpha"})
        .model_copy(update={"allowed_projects": frozenset()})
    )
    with patch.object(MockHeaderAuth, "resolve_caller", return_value=restricted):
        limited = read_both(client, key, "alpha")
    for value in (ref, sha):
        assert value in json.dumps(full)
        assert value not in json.dumps(limited)
    evidence("project-visibility", full=full, limited=limited)


@pytest.mark.parametrize("extra", ["beta", "alpha", "shared", "initial"])
def test_wiki_approval_never_covers_another_file(cold, kb, repos, engine, extra):
    client, body, applied = cold
    previous = None
    if extra != "initial":
        previous = checked(client.post(API, json=body))["target_snapshot_id"]
    pins = repos.heads | {ALPHA: applied.last_applied_commit}
    repo = {"alpha": ALPHA, "shared": SHARED}.get(extra, BETA)
    suffix = "_meta/categories.yaml" if repo == SHARED else "PIT-0001.md"
    branch = applied.target_branch if repo == ALPHA else "revision"
    pins[repo] = edit(kb, repo, pins[repo], suffix, lambda s: s + "\n# unrelated\n", branch)
    target = kb.build(pins).snapshot_id
    request = body | dict(expected_old_snapshot_id=previous, target_snapshot_id=target)
    response = client.post(API, json=request)
    assert response.status_code == 409
    assert active(engine) == previous
    evidence(
        "cold-rejected-" + extra,
        request=request,
        status=response.status_code,
        response=response.json(),
        active=active(engine),
    )


def test_successive_approved_delta_keeps_other_repos(cold, kb, repos, engine):
    client, body, _ = cold
    previous = checked(client.post(API, json=body))["target_snapshot_id"]
    settings = Settings(demo_git_dir=repos.root)
    who = bootstrap.build_auth(settings).resolve_caller(REVIEW)
    migration = bootstrap.build_migrations(settings, kb)
    batch = migration.create(who, BatchRequest(product="beta"))
    migration.populate(batch.batch_id)
    row = migration.list_rows(who, batch.batch_id)[0]
    applied = migration.decide(
        who, row.migration_id, Decision(decision="approve", expected_blob_sha=None)
    )
    target = kb.build({BETA: applied.last_applied_commit}).snapshot_id
    request = body | dict(
        expected_old_snapshot_id=previous, target_snapshot_id=target, wiki_batch_id=batch.batch_id
    )
    result = checked(client.post(API, json=request), "approved-delta")
    assert result["status"] == "completed" and active(engine) == target


@pytest.mark.parametrize("extra", ["access", "deprecated", "body", "links", "vocab", "promote"])
def test_disable_searchable_needs_review(cold, kb, repos, engine, extra):
    client, body, _ = cold
    checked(client.post(API, json=body))

    def change(text):
        assert "status: needs_review" in text and "ai_access: true" in text
        if extra == "deprecated":
            return text.replace("status: needs_review", "status: deprecated")
        if extra == "promote":
            return disable(text).replace("status: needs_review", "status: published")
        return disable(text) + ("\nextra\n" if extra == "body" else "")

    pins = {BETA: edit(kb, BETA, repos.heads[BETA], "CASE-0003.md", change)}
    if extra in ("links", "vocab"):
        path = "relations/cross_links.yaml" if extra == "links" else "_meta/categories.yaml"
        pins[SHARED] = edit(kb, SHARED, repos.heads[SHARED], path, lambda s: s + "\n# extra\n")
    target = kb.build(pins).snapshot_id
    ref = BETA + ":CASE-0003"
    response = client.post(API, json=disable_body(body, target, ref))
    if extra not in ("access", "deprecated"):
        assert response.status_code == 409 and active(engine) == body["target_snapshot_id"]
        return
    row = checked(response, "needs-review-" + extra)
    assert row["status"] == "completed" and active(engine) == target
    smoke = row["precondition_receipt_json"]["smoke"]
    assert smoke["disabled_nodes"] == [ref] and smoke["snapshot_id"] == target
    assert set(smoke["tools"]) == {"ls", "grep", "search", "read", "graph"}
    directory = repos.file(BETA, "CASE-0003").parent.relative_to(repos.root / BETA)
    # The KB router otherwise constructs a second pool outside the test database lifetime.
    with patch.object(bootstrap, "build_kb", return_value=kb):
        verify_tool_reads(client, ref, target, body["target_snapshot_id"], str(directory), extra)


def verify_tool_reads(client, ref, snapshot, old, directory, mode):
    url = "/api/v1/kb/tools/"
    headers = {"x-bwd-user": "beta"}
    q = dict(product="beta", run_id="confirm-" + mode, failure_object_key=ref)
    prior = checked(
        client.post(url + "read", headers=headers, json=q | dict(snapshot_id=old, node_ref=ref))
    )
    assert prior["snapshot_id"] == old and prior["node_ref"] == ref
    observations = {}
    for name, fields in {
        "ls": dict(dir=directory),
        "grep": dict(dir=directory, pattern="CASE-0003"),
        "search": dict(query="CASE-0003", limit=20),
        "read": dict(node_ref=ref),
        "graph": dict(node_ref=ref),
    }.items():
        # Omit the pin so this also exercises the caller's live default.
        request = q | fields
        reply = client.post(url + name, headers=headers, json=request)
        if name in ("read", "graph"):
            assert reply.status_code == 404
        else:
            result = checked(reply)
            assert result["snapshot_id"] == snapshot
            assert ref not in {i.get("node_ref") for i in result["items"]}
            assert ref not in result.get("expanded_node_refs", [])
        observations[name] = dict(
            url=str(reply.request.url),
            request=request,
            status=reply.status_code,
            response=reply.json(),
        )
    evidence("tools-" + mode, previous_read=prior, live_snapshot=snapshot, probes=observations)


def test_pending_wiki_approval_withdrawn(cold, engine):
    from sqlalchemy import select

    from bwd.domains.release.facade import Releases
    from bwd.kernel.models import KbWikiMigrationBatch, Release

    client, body, _ = cold
    with patch.object(Releases, "_drive", side_effect=RuntimeError), pytest.raises(RuntimeError):
        client.post(API, json=body)
    with Session(engine) as db, db.begin():
        db.get_one(KbWikiMigrationBatch, body["wiki_batch_id"]).status = "rejected_below_threshold"
        key = db.scalars(select(Release.release_id).filter_by(status="pending")).one()
    url = f"{API}/{key}"
    assert client.post(url + "/resume").status_code == 409
    assert active(engine) is None
    row = checked(client.get(url), "withdrawn-wiki")
    assert row["status"] == "failed" and row["pending_operation"] is None


def test_scope_rollback_audit(cold, kb, repos, engine):
    client, body, _ = cold
    checked(client.post(API, json=body))
    ref = BETA + ":CASE-0003"
    sha = edit(kb, BETA, repos.heads[BETA], "CASE-0003.md", disable)
    target = kb.build({BETA: sha}).snapshot_id
    released = checked(client.post(API, json=disable_body(body, target, ref)))
    back = checked(client.post(f"{API}/{released['release_id']}/rollback", json={}))
    key = back["release_id"]
    with Session(engine) as db, db.begin():
        db.add(
            ReleaseAuditEvent(
                release_id=key, event_type="completed", detail_json={"details": [sha, ref]}
            )
        )
    for user in ("beta", "alpha"):
        observed = read_both(client, key, user)
        assert (
            observed["precondition_receipt_json"]["reverted_release_id"] == released["release_id"]
        )
        assert (ref in json.dumps(observed)) == (user == "beta")
        assert (sha in json.dumps(observed)) == (user == "beta")
