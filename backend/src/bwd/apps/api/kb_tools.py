from collections.abc import Callable
from functools import cache
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from bwd.apps import bootstrap
from bwd.domains.kb import facade as kb
from bwd.domains.workbench.facade import pattern_summaries, pattern_titles
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.settings import Settings


def enrich(graph: kb.Graph, service: kb.KnowledgeBase, who: TrustedCallerIdentity) -> None:
    anchors = {
        n.node_ref.split(":", 1)[1]: n for n in graph.nodes if n.node_type == "problem_pattern"
    }
    for key, summary in pattern_summaries(service.engine, list(anchors), caller=who).items():
        node = anchors[key]
        node.title = summary.title
        node.status = summary.status
        node.occurrences_4w = summary.occurrences_4w
        node.skill_id = summary.skill_id


def tools_router(
    settings: Settings,
    service: Callable[[], kb.KnowledgeBase],
    caller: Callable[[Request], TrustedCallerIdentity],
) -> APIRouter:
    router = APIRouter()
    Identity = Annotated[TrustedCallerIdentity, Depends(caller)]

    @cache
    def tools() -> kb.Retrieval:
        return bootstrap.build_retrieval(settings, service())

    @cache
    def wiki() -> kb.WikiMigrations:
        return bootstrap.build_migrations(settings, service())

    @router.post("/tools/ls")
    def ls(body: kb.ListQuery, who: Identity) -> kb.Listing:
        return tools().ls(who, body)

    @router.post("/tools/grep")
    def grep(body: kb.GrepQuery, who: Identity) -> kb.Matches:
        return tools().grep(who, body)

    @router.post("/tools/read")
    def read(body: kb.NodeRead | kb.WikiRead, who: Identity) -> kb.ReadResult:
        return tools().read(who, body)

    @router.post("/tools/search")
    def search(body: kb.SearchQuery, who: Identity) -> kb.SearchResults:
        return tools().search(who, body)

    @router.post("/tools/graph")
    def graph(body: kb.Neighbors, who: Identity) -> kb.Graph:
        result = tools().graph(who, body)
        patterns = [n for n in result.nodes if n.node_type == "problem_pattern"]
        titles = pattern_titles(
            service().engine,
            [n.node_ref.split(":", 1)[1] for n in patterns],
            caller=kb.narrow(who, body.product, body.project),
        )
        for n in patterns:
            n.title = titles.get(n.node_ref.split(":", 1)[1], n.title)
        return result

    @router.post("/tools/wiki_search")
    def wiki_search(body: kb.WikiQuery, who: Identity) -> kb.WikiResults:
        return tools().wiki_search(who, body)

    @router.post("/graph")
    def human_graph(body: kb.HumanGraph, who: Identity) -> kb.Graph:
        scoped = kb.narrow(who, body.product, body.project)
        result = service().graph(scoped, body.snapshot_id, body.node_ref, body.hops)
        enrich(result, service(), scoped)
        return result

    @router.post("/search")
    def human_search(body: kb.HumanSearch, who: Identity) -> kb.SearchResults:
        return tools().human_search(who, body)

    @router.post("/wiki-migrations/batches", status_code=202)
    def create_batch(body: kb.BatchRequest, who: Identity) -> kb.BatchView:
        return wiki().create(who, body)

    @router.get("/wiki-migrations/batches/{batch_id}")
    def batch(batch_id: str, who: Identity) -> kb.BatchView:
        return wiki().batch(who, batch_id)

    @router.get("/wiki-migrations")
    def migrations(
        who: Identity, batch_id: str | None = None, product: str | None = None
    ) -> list[kb.MigrationView]:
        return wiki().list_rows(kb.narrow(who, product, None), batch_id)

    @router.get("/wiki-migrations/{migration_id}")
    def migration(migration_id: str, who: Identity) -> kb.MigrationDetail:
        return wiki().detail(who, migration_id)

    @router.post("/wiki-migrations/{migration_id}/decision")
    def decide(migration_id: str, body: kb.Decision, who: Identity) -> kb.MigrationView:
        return wiki().decide(who, migration_id, body)

    return router
