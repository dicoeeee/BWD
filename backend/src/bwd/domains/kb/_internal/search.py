"""Fuse four bounded recall lists before reranking; expand only checked edges."""

import re
from collections import defaultdict
from typing import Any

from sqlalchemy import ColumnElement, Integer, cast, func, literal, select, tuple_
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.enums import KbDocType, KbEdgeType, KbItemStatus
from bwd.kernel.errors import ForbiddenError
from bwd.kernel.models.kb import KbBlob as Blob
from bwd.kernel.models.kb import KbSnapshot
from bwd.kernel.models.kb import KbSnapshotBlob as Member

from . import graph_query, reranker
from .documents import Scope
from .embedding import Models
from .files import source_url
from .tool_types import Card, HumanSearch, SearchFields, SearchResults

RETRIEVAL_EDGES = {
    KbEdgeType.HAS_PITFALL,
    KbEdgeType.GUIDED_BY,
    KbEdgeType.INSTANCE_OF,
    KbEdgeType.CONFLICTS_WITH,
    KbEdgeType.SUPERSEDES,
}


def search(
    db: Session,
    snap: KbSnapshot,
    who: TrustedCallerIdentity,
    q: SearchFields,
    models: Models,
    *,
    enhanced: bool = True,
) -> SearchResults:
    human = isinstance(q, HumanSearch)
    filters = [
        Member.snapshot_id == snap.snapshot_id,
        Member.node_type != "meta_cross_links",
        graph_query.visible(who, management=human),
    ]
    if isinstance(q, HumanSearch):
        if not who.is_bwd_reviewer and (
            q.status in ("draft", "deprecated") or q.ai_access is False
        ):
            raise ForbiddenError("Lifecycle search requires a reviewer")
        if q.repo_id is not None:
            filters.append(Member.repo_id == q.repo_id)
        if q.scope is not None:
            filters.append(Blob.scope_level == q.scope)
        if q.status is not None:
            filters.append(Member.status == q.status)
        if q.ai_access is not None:
            filters.append(Member.ai_access == q.ai_access)
    if q.category:
        filters.append(Blob.category_code == q.category)
    if q.tech:
        filters.append(Blob.frontmatter_json["tech_entities"].contains([{"id": q.tech}]))
    if q.node_type:
        filters.append(Member.node_type == q.node_type)
    base = (
        select(Member.repo_id, Member.node_id).join(Blob, graph_query.content_key()).where(*filters)
    )
    fingerprint = func.word_similarity(q.query, Blob.fingerprint_text)
    tokens = sorted(reranker.terms(q.query))[:32]
    # Strip tsquery syntax; plainto_tsquery parses each term as data before OR composition.
    lex_query: ColumnElement[Any] = func.plainto_tsquery("simple", q.query)
    for token in tokens:
        lex_query = lex_query.op("||")(func.plainto_tsquery("simple", token))
    lexical = func.ts_rank_cd(Blob.fts_tsv, lex_query) + func.word_similarity(q.query, Blob.title)
    facets = func.concat_ws(" ", Blob.category_code, Blob.frontmatter_json["tech_entities"].astext)
    entity = sum(
        (cast(func.strpos(func.lower(facets), t) > 0, Integer) for t in tokens), literal(0.0)
    )
    lanes = [
        ("fingerprint", fingerprint, 1.4),
        ("text", lexical, 1.2),
        ("category/tech", entity, 0.8),
    ]
    version = snap.repo_commits[next(iter(snap.repo_commits))]["indexer_version"]
    encoder = models.for_snapshot(version)
    vector = encoder.embed(q.query, query=True)
    lanes.append(
        (
            "vector",
            1.0 - Blob.summary_embedding.cosine_distance(vector),
            0.25 if encoder.mode == "stub" else 1.0,
        )
    )
    fusion: dict[tuple[str, str], float] = defaultdict(float)
    reasons: dict[tuple[str, str], list[str]] = defaultdict(list)
    for label, score, weight in lanes:
        stmt = (
            base.add_columns(score)
            .order_by(score.desc().nullslast(), Member.repo_id, Member.node_id)
            .limit(30)
        )
        for rank, row in enumerate(db.execute(stmt)):
            repo, node, value = row[0], row[1], row[2]
            if value is not None and (value > 0 or label == "vector"):
                key = repo, node
                fusion[key] += weight / (10 + rank)
                reasons[key].append(label)
    keys = sorted(fusion, key=lambda k: (-fusion[k], k))[:30]
    rows = {
        (m.repo_id, m.node_id): (m, b)
        for m, b in db.execute(
            select(Member, Blob)
            .join(Blob, graph_query.content_key())
            .where(*filters, tuple_(Member.repo_id, Member.node_id).in_(keys))
        )
    }
    if enhanced:
        passages = []
        for k in keys:
            blob = rows[k][1]
            passages.append(
                "\n".join(
                    (
                        blob.title,
                        blob.summary,
                        blob.fingerprint_text,
                        blob.rendered_markdown.split("---", 2)[-1],
                    )
                )
            )
        relevance = dict(zip(keys, reranker.scores(models, q.query, passages), strict=True))
        keys.sort(key=lambda k: (-relevance[k], -fusion[k], k))
    cards = []
    for k in keys[: q.limit]:
        m, b = rows[k]
        applicable = re.search(
            r"(?m)^#{1,6} (?:适用条件|适用范围)[^\n]*\n\s*([^#\n][^\n]*)", b.rendered_markdown
        )
        cards.append(
            Card(
                node_ref=f"{m.repo_id}:{m.node_id}",
                node_type=KbDocType(m.node_type),
                file_path=m.file_path,
                title=b.title,
                summary=b.summary,
                snapshot_id=snap.snapshot_id,
                version=m.blob_sha,
                source_url=source_url(m),
                scope=Scope.model_validate(b.frontmatter_json["scope"]),
                access_scope=b.access_scope,
                status=KbItemStatus(b.status),
                ai_access=b.ai_access,
                match_reason=", ".join(reasons[k]),
                applicability_hint=applicable[1][:240] if applicable else b.summary[:240],
            )
        )
    expanded: set[str] = set()
    if enhanced and cards:
        seeds = {c.node_ref for c in cards}
        graph = graph_query.expand(db, snap, who, seeds, q.hops, RETRIEVAL_EDGES)
        expanded = {n.node_ref for n in graph.nodes} - seeds
        for c in cards:
            for edge in graph.edges:
                if edge.src_ref == c.node_ref:
                    if edge.edge_type == "HAS_PITFALL":
                        c.pitfall_count += 1
                    if edge.edge_type == "GUIDED_BY":
                        c.related_playbooks.append(edge.dst_ref)
                if edge.edge_type in ("CONFLICTS_WITH", "SUPERSEDES") and c.node_ref in (
                    edge.src_ref,
                    edge.dst_ref,
                ):
                    other = edge.dst_ref if edge.src_ref == c.node_ref else edge.src_ref
                    c.conflict_warnings.append(f"{edge.edge_type} {other}")
    return SearchResults(
        snapshot_id=snap.snapshot_id, items=cards, expanded_node_refs=sorted(expanded)
    )
