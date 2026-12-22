"""Snapshot detail and candidate Git operations, including both sides of a historical diff."""

import difflib
import re
from uuid import uuid4

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.enums import KbDocType
from bwd.kernel.errors import ForbiddenError, GitConflictError, NotFoundError
from bwd.kernel.models.kb import KbBlob, KbSnapshot, KbSnapshotBlob
from bwd.ports.kb_git import GitBlob, GitCommitReceipt, KbGitPort, PromotionPrReceipt

from . import files, graph_query
from .ci_validator import admit, check_commits, load_trees
from .documents import (
    FOLDERS,
    SHARED,
    AdmissionError,
    Member,
    parse_document,
    parse_member,
    resolve_ref,
    scan_secrets,
)
from .views import Item


def require_agent_citation(
    db: Session, who: TrustedCallerIdentity, item: Item, current: str
) -> None:
    refs = {item.node_ref}
    visible = {n.node_ref for n in item.graph.nodes}
    for key in ("related_playbooks", "pitfalls"):
        refs.update(
            visible.intersection(
                resolve_ref(item.repo_id, ref) for ref in item.frontmatter.get(key, [])
            )
        )
    for edge in item.graph.edges:
        if edge.edge_type == "CONFLICTS_WITH" and item.node_ref in (edge.src_ref, edge.dst_ref):
            refs.update((edge.src_ref, edge.dst_ref))
        elif edge.edge_type == "HAS_PITFALL" and edge.src_ref == item.node_ref:
            refs.add(edge.dst_ref)
    wanted = {tuple(ref.split(":", 1)) for ref in refs}
    declarations = {
        (edge.repo_id, edge.file_path)
        for edge in item.graph.edges
        if item.node_ref in (edge.src_ref, edge.dst_ref) and {edge.src_ref, edge.dst_ref} <= refs
    }
    for snapshot in {current, item.snapshot_id}:
        seen = db.execute(
            select(KbSnapshotBlob.repo_id, KbSnapshotBlob.node_id).where(
                KbSnapshotBlob.snapshot_id == snapshot,
                graph_query.visible(who),
                KbSnapshotBlob.status == "published",
                tuple_(KbSnapshotBlob.repo_id, KbSnapshotBlob.node_id).in_(wanted),
            )
        ).all()
        if set(seen) != wanted:
            raise NotFoundError("Unknown Agent-readable source")
        if declarations:
            files_seen = db.execute(
                select(KbSnapshotBlob.repo_id, KbSnapshotBlob.file_path).where(
                    KbSnapshotBlob.snapshot_id == snapshot,
                    graph_query.visible(who),
                    KbSnapshotBlob.status == "published",
                    tuple_(KbSnapshotBlob.repo_id, KbSnapshotBlob.file_path).in_(declarations),
                )
            ).all()
            if set(files_seen) != declarations:
                raise NotFoundError("Unknown Agent-readable relation")


def item_row(
    db: Session,
    who: TrustedCallerIdentity,
    snap: KbSnapshot,
    repo: str,
    node: str,
) -> tuple[KbSnapshotBlob, KbBlob]:
    row = db.execute(
        select(KbSnapshotBlob, KbBlob)
        .join(KbBlob, graph_query.content_key())
        .where(
            KbSnapshotBlob.snapshot_id == snap.snapshot_id,
            KbSnapshotBlob.repo_id == repo,
            KbSnapshotBlob.node_id == node,
            KbSnapshotBlob.node_type != "meta_cross_links",
            graph_query.visible(who, management=True),
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("KB item not found")
    return row[0], row[1]


def detail(
    db: Session,
    who: TrustedCallerIdentity,
    snap: KbSnapshot,
    repo: str,
    node: str,
    *,
    can_build: bool,
) -> Item:
    member, blob = item_row(db, who, snap, repo, node)
    ref = f"{repo}:{node}"
    graph = graph_query.expand(db, snap, who, [ref], 1)
    # Keep the human card global. Only a single product (or shared alone) can
    # contribute declarations, related documents and warnings to an Agent read.
    agent = who
    if len(who.allowed_products) > 1:
        if repo == SHARED:
            agent = who.model_copy(update={"allowed_products": frozenset()})
        else:
            agent = graph_query.narrow(who, repo.removeprefix("bwd-kb-"), None)
    preview = None
    if graph.nodes and agent.can_read(member.access_scope):
        preview = files.read(
            db, snap, agent, ref, graph=graph if agent is who else None
        ).rendered_markdown
    return Item(
        snapshot_id=snap.snapshot_id,
        repo_id=repo,
        file_path=member.file_path,
        node_id=node,
        node_ref=ref,
        node_type=KbDocType(member.node_type),
        blob_sha=blob.blob_sha,
        title=blob.title,
        summary=blob.summary,
        frontmatter=blob.frontmatter_json,
        markdown=blob.rendered_markdown,
        can_prepare_emergency_disable=(
            can_build
            and snap.is_active_release
            and member.ai_access
            and member.status in graph_query.READABLE_STATES
        ),
        agent_product=next(iter(agent.allowed_products), None),
        agent_markdown=preview,
        graph=graph,
    )


def _git_item(
    tree: dict[str, GitBlob],
    who: TrustedCallerIdentity,
    node: str,
) -> tuple[str, Member] | None:
    match = None
    for path, file in tree.items():
        if path.partition("/")[0] not in FOLDERS.values() or not path.endswith(".md"):
            continue
        member = parse_member(path, file)
        if member is None or member.node_id != node:
            continue
        fields = member.fields
        if not who.can_read(fields.access_scope) or (
            not who.is_bwd_reviewer
            and (not fields.ai_access or fields.status not in graph_query.READABLE_STATES)
        ):
            raise NotFoundError("KB item not found")
        if match is not None:
            raise AdmissionError("Ambiguous document ID in revision")
        match = path, member
    return match


def _snapshot_commits(snap: KbSnapshot) -> dict[str, str]:
    return {r: v["commit_sha"] for r, v in snap.repo_commits.items()}


def edit(
    db: Session,
    git: KbGitPort,
    who: TrustedCallerIdentity,
    snap: KbSnapshot,
    repo: str,
    node: str,
    branch: str,
    markdown: str,
    expected_blob_sha: str,
) -> GitCommitReceipt:
    item_row(db, who, snap, repo, node)
    if repo == SHARED and not who.is_bwd_reviewer:
        raise ForbiddenError("Shared repository is maintained by BWD reviewers")
    if not re.fullmatch(r"candidate/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+", branch):
        raise AdmissionError("Expected a candidate branch")
    disable = branch.startswith("candidate/disable-")
    if disable:
        if not snap.is_active_release:
            raise GitConflictError("The online snapshot changed. Refresh before disabling.")
        base = snap.repo_commits[repo]["commit_sha"]
    else:
        try:
            base = git.resolve_commit(repo, f"refs/heads/{branch}")
        except NotFoundError:
            base = git.resolve_commit(repo, "refs/heads/main")
    # A product change can reference only its own tree and the pinned shared tree.
    # A shared edit must also preserve references from all product repositories.
    commits = _snapshot_commits(snap) if repo == SHARED else {SHARED: snap.shared_commit_sha}
    commits[repo] = base
    trees = load_trees(git, commits)
    current = _git_item(trees[repo], who, node)
    if current is None or current[1].file.blob_sha != expected_blob_sha:
        raise GitConflictError("Target blob changed")
    path = current[0]
    trees[repo][path] = GitBlob("pending", markdown.encode())
    checked = admit(trees).members[repo, path]
    if checked.node_id != node:
        raise AdmissionError("An item edit must retain its ID")
    if not who.can_read(checked.fields.access_scope):
        raise ForbiddenError("New access scope is outside caller grants")
    return git.commit_candidate_edit(
        repo,
        branch,
        path,
        markdown,
        expected_blob_sha,
        f"Edit {node}",
        expected_base_commit=base,
        base_repo_id=repo if disable else None,
    )


def historical_diff(
    git: KbGitPort,
    who: TrustedCallerIdentity,
    repo: str,
    node: str,
    from_sha: str,
    to_sha: str,
) -> str:
    if repo not in graph_query.allowed_repos(who):
        raise NotFoundError("KB repository not found")
    check_commits({repo: from_sha})
    check_commits({repo: to_sha})
    before = _git_item(git.read_tree(repo, from_sha), who, node)
    after = _git_item(git.read_tree(repo, to_sha), who, node)
    if before is None and after is None:
        raise NotFoundError("KB item not found")
    if before and after and before[0] == after[0]:
        return git.diff_between_commits(repo, before[0], from_sha, to_sha)
    # A rename or path reuse must never include the bytes of a different item.
    old = before[1].file.content.decode().splitlines(keepends=True) if before else []
    new = after[1].file.content.decode().splitlines(keepends=True) if after else []
    first = f"a/{before[0]}" if before else "/dev/null"
    last = f"b/{after[0]}" if after else "/dev/null"
    if before and after and old == new:
        return f"rename from {before[0]}\nrename to {after[0]}\n"
    lines = difflib.unified_diff(old, new, fromfile=first, tofile=last)
    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines
    )


def promote(
    db: Session,
    git: KbGitPort,
    who: TrustedCallerIdentity,
    snap: KbSnapshot,
    repo: str,
    node: str,
    markdown: str,
) -> PromotionPrReceipt:
    member, _ = item_row(db, who, snap, repo, node)
    if repo == SHARED:
        raise AdmissionError("Promotion requires a product document")
    scan_secrets(markdown)
    doc = parse_document(markdown)
    if (
        doc.type != member.node_type
        or doc.access_scope != "internal-public"
        or doc.scope.level not in ("global", "stack_family")
        or doc.evidence_refs
        or doc.source_lineage_id
        or doc.derived_from
    ):
        raise AdmissionError("Provide public Markdown with product evidence removed")
    base = git.resolve_commit(SHARED, "refs/heads/main")
    trees = load_trees(git, {SHARED: base})
    path = f"{FOLDERS[doc.type]}/{doc.category}/{doc.id}.md"
    if path in trees[SHARED]:
        raise GitConflictError("Public document already exists")
    trees[SHARED][path] = GitBlob("pending", markdown.encode())
    corpus = admit(trees)
    private_ids = {r.removeprefix("bwd-kb-") for r in snap.repo_commits if r != SHARED}
    for kind, entry in corpus.vocab.values():
        if kind == "scope" and entry.level in ("product", "project"):
            private_ids.add(entry.id)
    if any(
        re.search(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])", markdown, re.I)
        for term in private_ids
    ):
        raise AdmissionError("Remove product or project identifiers from public Markdown")
    # Base the PR on shared/main so even its Git ancestry contains no product files.
    branch = f"promotion/{uuid4().hex}"
    edit_receipt = git.commit_candidate_edit(
        repo,
        branch,
        path,
        markdown,
        None,
        f"Propose {doc.id}",
        expected_base_commit=base,
        base_repo_id=SHARED,
    )
    return git.create_promotion_pr(
        repo,
        SHARED,
        branch,
        f"Promote {doc.id}",
        doc.title,
        expected_head_sha=edit_receipt.commit_sha,
    )
