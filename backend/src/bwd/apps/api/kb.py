"""Human KB management over authenticated, snapshot-scoped domain operations."""

from functools import cache
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from bwd.apps import bootstrap
from bwd.apps.api.kb_tools import enrich, tools_router
from bwd.domains.kb.facade import Item, KnowledgeBase, Snapshot, narrow
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.settings import Settings
from bwd.ports.kb_git import GitCommitReceipt, PromotionPrReceipt


class Inputs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SnapshotBuild(Inputs):
    repo_commits: dict[str, str] = Field(default_factory=dict)


class ScopeQuery(Inputs):
    product: str | None = None
    project: str | None = None


class ItemQuery(ScopeQuery):
    snapshot_id: str | None = None


class DiffQuery(ScopeQuery):
    from_sha: str
    to_sha: str


class Promotion(Inputs):
    snapshot_id: str | None = None
    markdown: str = Field(min_length=1)


class Edit(Promotion):
    expected_blob_sha: str = Field(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
    branch: str = Field(
        default="candidate/kb",
        description="Edit branch, or new candidate/disable-* from the active snapshot pin.",
    )


class ItemDiff(BaseModel):
    repo_id: str
    node_id: str
    from_sha: str
    to_sha: str
    diff: str


def kb_routes(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/kb")
    auth = bootstrap.build_auth(settings)

    def caller(request: Request) -> TrustedCallerIdentity:
        return auth.resolve_caller(request.headers)

    @cache
    def kb() -> KnowledgeBase:
        return bootstrap.build_kb(settings)

    @router.get("/snapshots")
    def snapshots(
        query: Annotated[ScopeQuery, Query()],
        who: Annotated[TrustedCallerIdentity, Depends(caller)],
    ) -> list[Snapshot]:
        return kb().snapshots(narrow(who, query.product, query.project))

    @router.post("/snapshots/build")
    def build(
        body: SnapshotBuild, who: Annotated[TrustedCallerIdentity, Depends(caller)]
    ) -> Snapshot:
        return kb().request_build(who, body.repo_commits)

    @router.get("/items/{repo_id}/{node_id}")
    def detail(
        repo_id: str,
        node_id: str,
        query: Annotated[ItemQuery, Query()],
        who: Annotated[TrustedCallerIdentity, Depends(caller)],
    ) -> Item:
        item = kb().item(
            who, repo_id, node_id, query.snapshot_id, product=query.product, project=query.project
        )
        enrich(item.graph, kb(), narrow(who, query.product, query.project))
        return item

    @router.put("/items/{repo_id}/{node_id}")
    def edit(
        repo_id: str,
        node_id: str,
        body: Edit,
        who: Annotated[TrustedCallerIdentity, Depends(caller)],
    ) -> GitCommitReceipt:
        return kb().edit(
            who,
            repo_id,
            node_id,
            body.snapshot_id,
            body.branch,
            body.markdown,
            body.expected_blob_sha,
        )

    @router.post("/items/{repo_id}/{node_id}/promote")
    def promote(
        repo_id: str,
        node_id: str,
        body: Promotion,
        who: Annotated[TrustedCallerIdentity, Depends(caller)],
    ) -> PromotionPrReceipt:
        return kb().promote(who, repo_id, node_id, body.snapshot_id, body.markdown)

    @router.get("/items/{repo_id}/{node_id}/diff")
    def diff(
        repo_id: str,
        node_id: str,
        query: Annotated[DiffQuery, Query()],
        who: Annotated[TrustedCallerIdentity, Depends(caller)],
    ) -> ItemDiff:
        return ItemDiff(
            repo_id=repo_id,
            node_id=node_id,
            from_sha=query.from_sha,
            to_sha=query.to_sha,
            diff=kb().diff(
                narrow(who, query.product, query.project),
                repo_id,
                node_id,
                query.from_sha,
                query.to_sha,
            ),
        )

    router.include_router(tools_router(settings, kb, caller))
    return router
