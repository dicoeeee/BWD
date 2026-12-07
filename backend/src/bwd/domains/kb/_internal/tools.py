from datetime import UTC, datetime

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import NotFoundError
from bwd.ports.corp_wiki import CorpWikiPort

from . import files, graph_query, search
from .budget import account
from .documents import AdmissionError
from .embedding import Models
from .tool_types import (
    AgentQuery,
    GrepQuery,
    HumanSearch,
    Listing,
    ListQuery,
    Matches,
    Neighbors,
    NodeRead,
    ReadResult,
    SearchQuery,
    SearchResults,
    WikiQuery,
    WikiRead,
    WikiResults,
)
from .views import Graph


class Retrieval:
    def __init__(
        self, engine: Engine, models: Models, wiki: CorpWikiPort, snapshot_id: str | None
    ) -> None:
        self.engine, self.models, self.wiki, self.snapshot_id = engine, models, wiki, snapshot_id

    def ls(self, who: TrustedCallerIdentity, q: ListQuery) -> Listing:
        who = graph_query.narrow(who, q.product, q.project)
        with account(self.engine, q, "ls", product(who, q), self.snapshot_id) as (db, _, snap):
            assert snap is not None
            return files.listing(db, snap, who, q.dir)

    def grep(self, who: TrustedCallerIdentity, q: GrepQuery) -> Matches:
        who = graph_query.narrow(who, q.product, q.project)
        with account(self.engine, q, "grep", product(who, q), self.snapshot_id) as (db, log, snap):
            assert snap is not None
            result, heavy = files.grep(db, snap, who, q)
            log.query_text = q.pattern
            log.read_node_ids, log.counted_as_doc_read = heavy, bool(heavy)
            log.returned_case_ids = sorted(
                {i.node_ref for i in result.items if i.node_type == "case"}
            )
            return result

    def read(self, who: TrustedCallerIdentity, q: NodeRead | WikiRead) -> ReadResult:
        who = graph_query.narrow(who, q.product, q.project)
        with account(
            self.engine, q, "read", product(who, q), self.snapshot_id, wiki=isinstance(q, WikiRead)
        ) as (db, log, snap):
            if isinstance(q, WikiRead):
                if q.wiki_page_id not in {p.page_id for p in self.wiki.list_pages([q.product])}:
                    raise NotFoundError("Wiki page not found in product")
                page = self.wiki.get_page(q.wiki_page_id)
                log.read_node_ids = [page.page_id]
                return ReadResult(
                    case_source_id="corp-wiki",
                    snapshot_id=None,
                    wiki_page_id=page.page_id,
                    version=page.revision,
                    source_url=page.url,
                    read_at=datetime.now(UTC),
                    rendered_markdown=page.raw_content,
                )
            assert snap is not None
            result = files.read(db, snap, who, q.node_ref)
            assert result.node_ref is not None
            log.read_node_ids = [result.node_ref]
            return result

    def search(self, who: TrustedCallerIdentity, q: SearchQuery) -> SearchResults:
        who = graph_query.narrow(who, q.product, q.project)
        with account(self.engine, q, "search", product(who, q), self.snapshot_id) as (
            db,
            log,
            snap,
        ):
            assert snap is not None
            result = search.search(db, snap, who, q, self.models)
            log.query_text = q.query
            log.seed_node_ids = [i.node_ref for i in result.items]
            log.expanded_node_ids = result.expanded_node_refs
            log.returned_case_ids = [i.node_ref for i in result.items if i.node_type == "case"]
            return result

    def human_search(
        self, who: TrustedCallerIdentity, q: HumanSearch, *, enhanced: bool = True
    ) -> SearchResults:
        who = graph_query.narrow(who, q.product, q.project)
        with Session(self.engine) as db:
            snap = graph_query.ready_snapshot(db, q.snapshot_id or self.snapshot_id)
            return search.search(db, snap, who, q, self.models, enhanced=enhanced)

    def graph(self, who: TrustedCallerIdentity, q: Neighbors) -> Graph:
        who = graph_query.narrow(who, q.product, q.project)
        with account(self.engine, q, "graph", product(who, q), self.snapshot_id) as (db, _, snap):
            assert snap is not None
            graph = graph_query.expand(
                db,
                snap,
                who,
                [q.node_ref],
                q.hops,
                set(q.edge_types) if q.edge_types is not None else None,
            )
            if not graph.nodes:
                raise NotFoundError("KB graph node not found")
            return graph

    def wiki_search(self, who: TrustedCallerIdentity, q: WikiQuery) -> WikiResults:
        who = graph_query.narrow(who, q.product, q.project)
        with account(self.engine, q, "wiki_search", q.product, None, wiki=True) as (_, log, _snap):
            log.query_text = q.query
            hits = self.wiki.search_fallback(q.query, q.product, q.limit)
            return WikiResults(
                items=[
                    hit.model_copy(
                        update={"snippet": hit.snippet.encode()[:240].decode(errors="ignore")}
                    )
                    for hit in hits[: q.limit]
                ]
            )


def product(who: TrustedCallerIdentity, q: AgentQuery) -> str:
    if q.product:
        return q.product
    if len(who.allowed_products) > 1:
        raise AdmissionError("Select an authorized product for this tool call")
    return next(iter(who.allowed_products), "shared")
