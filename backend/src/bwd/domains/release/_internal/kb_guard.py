"""Re-run Git admission against exact pins and bind operational KB exceptions to evidence."""

import re
from pathlib import PurePosixPath
from time import monotonic
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.domains.kb import facade as kb
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError, ForbiddenError, NotFoundError
from bwd.kernel.models import (
    KbBlob,
    KbSnapshot,
    KbSnapshotBlob,
    KbVocabSnapshot,
    KbWikiMigration,
    KbWikiMigrationBatch,
    Release,
)

from .records import active, freeze, receipt, snapshot
from .types import Publish, Services


def index(db: Session, service: kb.KnowledgeBase, snap: KbSnapshot) -> dict[str, KbSnapshotBlob]:
    pins = {k: v["commit_sha"] for k, v in snap.repo_commits.items()}
    if set(pins) != set(service.repo_ids) or pins.get("bwd-kb-shared") != snap.shared_commit_sha:
        raise ConflictError("Incomplete KB composition")
    corpus = kb.validate_commits(service.git, pins)
    rows = db.scalars(select(KbSnapshotBlob).where(KbSnapshotBlob.snapshot_id == snap.snapshot_id))
    members = {f"{r.repo_id}:{r.node_id}": r for r in rows}
    if members.keys() != corpus.nodes.keys():
        raise ConflictError("Snapshot membership differs from Git")
    for m in members.values():
        file = corpus.members.get((m.repo_id, m.file_path))
        if (
            not file
            or file.node_id != m.node_id
            or file.file.blob_sha != m.blob_sha
            or m.indexer_version != snap.repo_commits[m.repo_id]["indexer_version"]
            or (file.fields.ai_access, file.fields.status, file.fields.access_scope, file.node_type)
            != (m.ai_access, m.status, m.access_scope, m.node_type)
        ):
            raise ConflictError("Snapshot member differs from Git")
    return members


def wiki(
    db: Session,
    service: kb.KnowledgeBase,
    who: TrustedCallerIdentity,
    target: KbSnapshot,
    members: dict[str, KbSnapshotBlob],
    key: str,
    previous: str | None,
) -> dict[str, Any]:
    batch = db.get(KbWikiMigrationBatch, key, with_for_update=True)
    if (
        not batch
        or batch.status != "approved"
        or not batch.sample_size
        or batch.sampled_checked != batch.sample_size
        or batch.sampled_passed < batch.reject_threshold * batch.sample_size
        or batch.product_id not in who.allowed_products
    ):
        raise ConflictError("Missing approved Wiki sampling evidence")
    rows = db.scalars(
        select(KbWikiMigration)
        .where(KbWikiMigration.batch_id == key, KbWikiMigration.review_status == "approved")
        .with_for_update()
    )
    files = []
    for row in rows:
        repo, path = row.target_repo_id, row.target_file_path
        m = members.get(f"{repo}:{row.target_node_id}")
        if (
            not m
            or row.product_id != batch.product_id
            or repo != f"bwd-kb-{batch.product_id}"
            or not row.last_applied_commit
            or m.file_path != path
            or m.blob_sha != row.last_applied_blob_sha
            or not who.can_read(m.access_scope)
        ):
            raise ConflictError("Wiki Git apply is missing or differs from snapshot")
        pin = target.repo_commits[repo]["commit_sha"]
        change = service.git.last_file_change(repo, pin, path)
        if not change or change.commit_sha != row.last_applied_commit:
            raise ConflictError("Snapshot does not contain the approved Wiki commit")
        files.append(
            dict(repo_id=repo, file_path=path, commit=change.commit_sha, blob_sha=m.blob_sha)
        )
    if len(files) < max(1, batch.sampled_passed):
        raise ConflictError("Wiki batch has no completed writes")
    old = snapshot(db, previous) if previous else None
    if old:
        index(db, service, old)
        if vocab(db, old) != vocab(db, target):
            raise ConflictError("Wiki approval does not cover vocabulary changes")
    approved = {(f["repo_id"], f["file_path"]) for f in files}
    changed = git_delta(service, old, target)
    if not changed or not changed <= approved:
        raise ConflictError("Every changed file must belong to this approved Wiki batch")
    return dict(wiki_batch_id=key, files=files)


def git_delta(
    service: kb.KnowledgeBase, old: KbSnapshot | None, target: KbSnapshot
) -> set[tuple[str, str]]:
    """Compare complete pinned trees, including files not represented by indexed nodes."""
    changed: set[tuple[str, str]] = set()
    for repo, pin in target.repo_commits.items():
        if old:
            prior = old.repo_commits[repo]
            if pin["indexer_version"] != prior["indexer_version"]:
                raise ConflictError("Operational KB exceptions cannot replace the indexer")
            base = prior["commit_sha"]
        else:
            # Wiki candidate branches start at main before the first release.
            base = service.git.resolve_commit(repo, "refs/heads/main")
        if pin["commit_sha"] == base:
            continue
        left = service.git.read_tree(repo, base)
        right = service.git.read_tree(repo, pin["commit_sha"])
        changed.update(
            (repo, path) for path in left.keys() | right.keys() if left.get(path) != right.get(path)
        )
    return changed


def vocab(db: Session, s: KbSnapshot) -> dict[str, Any]:
    return {
        v.node_id: (v.node_type, v.name, v.aliases, v.parent_id, v.meta)
        for v in db.scalars(
            select(KbVocabSnapshot).where(KbVocabSnapshot.shared_commit_sha == s.shared_commit_sha)
        )
    }


def content(db: Session, m: KbSnapshotBlob) -> tuple[dict[str, Any], str]:
    blob = db.get_one(KbBlob, (m.blob_sha, m.indexer_version))
    fields = {k: v for k, v in blob.frontmatter_json.items() if k not in ("ai_access", "status")}
    boundary = re.match(
        r"\A---[ \t]*\r?\n.*?^---[ \t]*(?:\r?\n|\Z)", blob.rendered_markdown, re.M | re.S
    )
    if not boundary:
        raise ConflictError("Missing document body")
    return fields, blob.rendered_markdown[boundary.end() :]


def diff(
    db: Session,
    service: kb.KnowledgeBase,
    old: KbSnapshot,
    target: KbSnapshot,
    after: dict[str, KbSnapshotBlob],
    nodes: tuple[str, ...],
) -> None:
    before = index(db, service, old)
    if before.keys() != after.keys() or vocab(db, old) != vocab(db, target):
        raise ConflictError("Emergency release changed membership or vocabulary")
    allowed = {(after[k].repo_id, after[k].file_path) for k in nodes if k in after}
    if git_delta(service, old, target) != allowed:
        raise ConflictError("Only the specified node files may change")
    for ref in nodes:
        a, b = before.get(ref), after.get(ref)
        if (
            not a
            or not b
            or a.node_type == "meta_cross_links"
            or a.file_path != b.file_path
            or not a.ai_access
            or a.status not in kb.READABLE_STATES
            or b.status not in (a.status, "deprecated")
            or (b.ai_access and b.status != "deprecated")
            or content(db, a) != content(db, b)
        ):
            raise ConflictError("Only ai_access=false or status=deprecated is permitted")


def smoke(
    tools: kb.Retrieval,
    who: TrustedCallerIdentity,
    snap: str,
    members: dict[str, KbSnapshotBlob],
    nodes: tuple[str, ...],
) -> dict[str, Any]:
    started = monotonic()
    run = "disable-" + uuid4().hex
    for ref in nodes:
        m = members[ref]
        if not who.can_read(m.access_scope) or not who.allowed_products:
            raise ForbiddenError("Cannot verify the requested node")
        product = m.repo_id.removeprefix("bwd-kb-")
        if product == "shared":
            product = sorted(who.allowed_products)[0]
        params: dict[str, Any] = dict(
            snapshot_id=snap, run_id=run, failure_object_key=ref, product=product
        )
        directory = str(PurePosixPath(m.file_path).parent)
        listing = tools.ls(who, kb.ListQuery(**params, dir=directory))
        grep = tools.grep(who, kb.GrepQuery(**params, dir=directory, pattern=m.node_id))
        search = tools.search(who, kb.SearchQuery(**params, query=m.node_id, limit=20))
        returned = {
            getattr(i, "node_ref", None) for i in [*listing.items, *grep.items, *search.items]
        }
        if set(nodes).intersection(returned | set(search.expanded_node_refs)) or any(
            x.snapshot_id != snap for x in (listing, grep, search)
        ):
            raise ConflictError("Disabled node visible in retrieval")
        try:
            tools.read(who, kb.NodeRead(**params, node_ref=ref))
        except NotFoundError:
            pass
        else:
            raise ConflictError("Disabled node still readable")
        try:
            tools.graph(who, kb.Neighbors(**params, node_ref=ref))
        except NotFoundError:
            pass
        else:
            raise ConflictError("Disabled node still graphable")
        if monotonic() - started > 30:
            raise ConflictError("Emergency smoke exceeded 30 seconds")
    return dict(
        snapshot_id=snap,
        run_id=run,
        disabled_nodes=list(nodes),
        tools=["ls", "grep", "search", "read", "graph"],
        elapsed_ms=int((monotonic() - started) * 1000),
    )


def verify(db: Session, svc: Services, who: TrustedCallerIdentity, r: Release, q: Publish) -> None:
    if active(db) != r.expected_old_snapshot_id:
        raise ConflictError("KB baseline drifted")
    target = snapshot(db, r.target_snapshot_id)
    members = index(db, svc.kb, target)
    if q.wiki_batch_id:
        extra = wiki(db, svc.kb, who, target, members, q.wiki_batch_id, r.expected_old_snapshot_id)
    else:
        diff(
            db, svc.kb, snapshot(db, r.expected_old_snapshot_id), target, members, q.disabled_nodes
        )
        extra = {"smoke": smoke(svc.tools, who, r.target_snapshot_id, members, q.disabled_nodes)}
    freeze(
        r, git_ci=dict(snapshot_id=r.target_snapshot_id, repo_commits=target.repo_commits), **extra
    )


def recheck_wiki(db: Session, svc: Services, who: TrustedCallerIdentity, row: Release) -> None:
    """Approval and the full Git delta must still hold when a pending switch resumes."""
    proof = receipt(row)
    target = snapshot(db, row.target_snapshot_id)
    if (
        not proof.get("wiki_batch_id")
        or proof.get("git_ci", {}).get("repo_commits") != target.repo_commits
    ):
        raise ConflictError("Missing or changed Wiki snapshot evidence")
    current = wiki(
        db,
        svc.kb,
        who,
        target,
        index(db, svc.kb, target),
        proof["wiki_batch_id"],
        row.expected_old_snapshot_id,
    )
    if sorted_files(current) != sorted_files(proof):
        raise ConflictError("Approved Wiki writes changed during the release")


def sorted_files(proof: dict[str, Any]) -> list[dict[str, str]]:
    return sorted(proof.get("files", []), key=lambda item: (item["repo_id"], item["file_path"]))
