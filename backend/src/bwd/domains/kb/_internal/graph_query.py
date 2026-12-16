"""Snapshot-scoped neighbourhoods shared by graph, read-inline and search expansion."""

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import ColumnElement, and_, or_, select, tuple_
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.digests import parse_node_ref
from bwd.kernel.enums import KbEdgeType, KbGraphNodeType
from bwd.kernel.errors import ForbiddenError, NotFoundError
from bwd.kernel.models.kb import KbBlob, KbBlobEdge, KbSnapshot, KbSnapshotBlob, KbVocabSnapshot

from .documents import PATTERN, SHARED, AdmissionError, resolve_ref
from .views import Graph, GraphEdge, GraphNode

Member = KbSnapshotBlob
READABLE_STATES = ("published", "needs_review")


def allowed_repos(who: TrustedCallerIdentity) -> set[str]:
    return {SHARED, *(f"bwd-kb-{p}" for p in who.allowed_products)}


def narrow(
    who: TrustedCallerIdentity, product: str | None, project: str | None
) -> TrustedCallerIdentity:
    if product is not None and product not in who.allowed_products:
        raise ForbiddenError("Product outside caller scope")
    if project is not None and project not in who.allowed_projects:
        raise ForbiddenError("Project outside caller scope")
    return who.model_copy(
        update={
            "allowed_products": frozenset({product}) if product else who.allowed_products,
            "allowed_projects": frozenset({project}) if project else who.allowed_projects,
        }
    )


def visible(who: TrustedCallerIdentity, *, management: bool = False) -> ColumnElement[bool]:
    scopes = {"internal-public", *(f"product:{p}" for p in who.allowed_products)}
    scopes.update(f"project:{p}/{j}" for p in who.allowed_products for j in who.allowed_projects)
    clause = and_(Member.repo_id.in_(allowed_repos(who)), Member.access_scope.in_(scopes))
    if management and who.is_bwd_reviewer:
        return clause
    return and_(clause, Member.ai_access.is_(True), Member.status.in_(READABLE_STATES))


def ready_snapshot(db: Session, snapshot_id: str | None) -> KbSnapshot:
    criterion = (
        KbSnapshot.is_active_release.is_(True)
        if snapshot_id is None
        else KbSnapshot.snapshot_id == snapshot_id
    )
    row = db.scalar(select(KbSnapshot).where(criterion, KbSnapshot.build_status == "ready"))
    if row is None:
        raise NotFoundError("Ready snapshot not found")
    return row


def content_key() -> ColumnElement[bool]:
    return and_(
        Member.blob_sha == KbBlob.blob_sha, Member.indexer_version == KbBlob.indexer_version
    )


def _nodes(
    db: Session,
    snap: KbSnapshot,
    who: TrustedCallerIdentity,
    refs: set[str],
) -> dict[str, GraphNode]:
    keys = [parse_node_ref(ref) for ref in refs]
    result = {}
    documents = [key for key in keys if key[0] not in ("pat", "vocab")]
    if documents:
        rows = db.execute(
            select(Member.repo_id, Member.node_id, Member.node_type, KbBlob.title)
            .join(KbBlob, content_key())
            .where(
                Member.snapshot_id == snap.snapshot_id,
                visible(who),
                Member.node_type != "meta_cross_links",
                tuple_(Member.repo_id, Member.node_id).in_(documents),
            )
        )
        for repo, node_id, kind, title in rows:
            ref = f"{repo}:{node_id}"
            result[ref] = GraphNode(node_ref=ref, node_type=KbGraphNodeType(kind), title=title)
    vocab = [node_id for prefix, node_id in keys if prefix == "vocab"]
    if vocab:
        for entry in db.scalars(
            select(KbVocabSnapshot).where(
                KbVocabSnapshot.shared_commit_sha == snap.shared_commit_sha,
                KbVocabSnapshot.node_id.in_(vocab),
            )
        ):
            ref = f"vocab:{entry.node_id}"
            result[ref] = GraphNode(
                node_ref=ref,
                node_type=KbGraphNodeType(entry.node_type),
                title=entry.name,
                aliases=entry.aliases,
                parent_id=entry.parent_id,
                meta=entry.meta,
            )
    return result


@dataclass
class _Declaration:
    repo: str
    node_id: str
    file_path: str
    pattern_id: str | None
    raw: KbBlobEdge
    src: str
    dst: str


def _adjacent(
    db: Session,
    snap: KbSnapshot,
    who: TrustedCallerIdentity,
    frontier: set[str],
) -> list[_Declaration]:
    variants = set(frontier)
    for ref in frontier:
        prefix, local = parse_node_ref(ref)
        if prefix not in ("vocab", "pat"):
            variants.add(local)
        if prefix == SHARED:
            variants.add(f"shared:{local}")
    rows = db.execute(
        select(
            Member.repo_id,
            Member.node_id,
            Member.file_path,
            KbBlob.frontmatter_json["pattern_id"].astext,
            KbBlobEdge,
        )
        .select_from(Member)
        .join(KbBlob, content_key())
        .join(
            KbBlobEdge,
            and_(
                KbBlobEdge.blob_sha == Member.blob_sha,
                KbBlobEdge.indexer_version == Member.indexer_version,
            ),
        )
        .where(
            Member.snapshot_id == snap.snapshot_id,
            visible(who),
            or_(KbBlobEdge.src_ref.in_(variants), KbBlobEdge.dst_ref.in_(variants)),
        )
    )
    declarations = []
    for row in rows:
        repo, node_id, path, pattern, raw = row[0], row[1], row[2], row[3], row[4]
        src, dst = resolve_ref(repo, raw.src_ref), resolve_ref(repo, raw.dst_ref)
        if src in frontier or dst in frontier:
            declarations.append(_Declaration(repo, node_id, path, pattern, raw, src, dst))
    return declarations


def expand(
    db: Session,
    snap: KbSnapshot,
    who: TrustedCallerIdentity,
    seeds: Iterable[str],
    hops: int,
    edge_types: set[KbEdgeType] | None = None,
) -> Graph:
    if hops not in (1, 2):
        raise AdmissionError("Expected one or two graph hops")
    try:
        centers = set()
        for seed in seeds:
            prefix, node = parse_node_ref(seed)
            centers.add(f"{SHARED if prefix == 'shared' else prefix}:{node}")
    except ValueError as error:
        raise AdmissionError("Invalid graph node_ref") from error
    nodes = _nodes(db, snap, who, centers)
    edges: dict[tuple[str, str, int], GraphEdge] = {}
    visited: set[str] = set()
    frontier = centers
    for _ in range(hops):
        if not frontier:
            break
        declarations = _adjacent(db, snap, who, frontier)
        if edge_types is not None:
            declarations = [d for d in declarations if d.raw.edge_type in edge_types]
        endpoints = _nodes(db, snap, who, {r for d in declarations for r in (d.src, d.dst)})
        visited.update(frontier)
        frontier = set()
        for d in declarations:
            src = endpoints.get(d.src)
            dst = endpoints.get(d.dst)
            if src is None:
                continue
            if (
                d.raw.edge_type == KbEdgeType.INSTANCE_OF
                and src.node_type == "case"
                and d.src == f"{d.repo}:{d.node_id}"
                and d.pattern_id
                and PATTERN.fullmatch(d.pattern_id)
                and d.dst == f"pat:{d.pattern_id}"
            ):
                dst = GraphNode(
                    node_ref=d.dst, node_type=KbGraphNodeType.PROBLEM_PATTERN, title=d.pattern_id
                )
            if dst is None or dst.node_type != d.raw.dst_node_type:
                continue
            nodes[d.src], nodes[d.dst] = src, dst
            edges[d.repo, d.node_id, d.raw.edge_seq] = GraphEdge(
                edge_id=f"edge:{d.repo}:{d.node_id}:{d.raw.blob_sha}:{d.raw.edge_seq}",
                repo_id=d.repo,
                file_path=d.file_path,
                blob_sha=d.raw.blob_sha,
                src_ref=d.src,
                dst_ref=d.dst,
                edge_type=KbEdgeType(d.raw.edge_type),
                properties=d.raw.properties,
                weight=d.raw.weight,
            )
            frontier.update((d.src, d.dst))
        frontier.difference_update(visited)
    return Graph(
        snapshot_id=snap.snapshot_id,
        nodes=[nodes[k] for k in sorted(nodes)],
        edges=[edges[k] for k in sorted(edges)],
    )
