"""Public interface for KB Git admission, candidate builds and versioned graph reads."""

from collections.abc import Mapping
from pathlib import Path

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.digests import validate_repo_id
from bwd.kernel.errors import ForbiddenError, NotFoundError
from bwd.kernel.models.kb import KbBlob, KbSnapshot, KbSnapshotBlob
from bwd.ports.kb_git import GitBlob, GitCommitReceipt, KbGitPort, PromotionPrReceipt

from ._internal import graph_query, indexer, items
from ._internal.budget import BudgetExhausted, DeadlineExceeded
from ._internal.ci_validator import validate_commits
from ._internal.documents import SHARED, AdmissionError, parse_member
from ._internal.embedding import Models
from ._internal.graph_query import READABLE_STATES, allowed_repos, narrow, ready_snapshot
from ._internal.migration_types import (
    BatchRequest,
    BatchView,
    Decision,
    MigrationDetail,
    MigrationView,
)
from ._internal.migrations import WikiMigrations
from ._internal.tool_types import (
    GrepQuery,
    HumanGraph,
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
from ._internal.tools import Retrieval
from ._internal.views import Graph, Item, Snapshot

__all__ = [
    "BudgetExhausted",
    "DeadlineExceeded",
    "BatchRequest",
    "BatchView",
    "Decision",
    "MigrationView",
    "MigrationDetail",
    "HumanGraph",
    "WikiMigrations",
    "GrepQuery",
    "HumanSearch",
    "Listing",
    "ListQuery",
    "Matches",
    "Neighbors",
    "NodeRead",
    "ReadResult",
    "SearchQuery",
    "SearchResults",
    "WikiQuery",
    "WikiRead",
    "WikiResults",
    "Retrieval",
    "AdmissionError",
    "Graph",
    "Item",
    "cited_item_in",
    "KnowledgeBase",
    "Snapshot",
    "narrow",
    "allowed_repos",
    "READABLE_STATES",
    "validate_commits",
    "file_access_scopes",
]


def file_access_scopes(files: Mapping[str, GitBlob], paths: list[str]) -> list[str]:
    scopes = set()
    for path in paths:
        if path in files and (member := parse_member(path, files[path])):
            scopes.add(member.fields.access_scope)
    return sorted(scopes)


class KnowledgeBase:
    def __init__(
        self,
        engine: Engine,
        git: KbGitPort,
        repo_ids: tuple[str, ...],
        model_mode: str = "stub",
        *,
        model_dir: Path | None = None,
        encoder_pin: str | None = None,
        reranker_pin: str | None = None,
    ) -> None:
        self.engine = engine
        self.git = git
        self.repo_ids = tuple(validate_repo_id(r) for r in repo_ids)
        if SHARED not in repo_ids or len(set(repo_ids)) != len(repo_ids):
            raise ValueError("Expected unique registered KB repositories including bwd-kb-shared")
        self.models = Models(model_mode, model_dir, encoder_pin, reranker_pin)

    def build(
        self,
        repo_commits: Mapping[str, str],
        *,
        preserve_confirmed_base: bool = False,
        expected_base: Mapping[str, str] | None = None,
    ) -> Snapshot:
        return indexer.build(
            self.engine,
            self.git,
            self.repo_ids,
            repo_commits,
            version=self.models.indexer_version,
            models=self.models,
            preserve_confirmed_base=preserve_confirmed_base,
            expected_base=expected_base,
        )

    def _can_build(self, who: TrustedCallerIdentity) -> bool:
        return who.is_bwd_reviewer and set(self.repo_ids) <= allowed_repos(who)

    def request_build(
        self, who: TrustedCallerIdentity, repo_commits: Mapping[str, str]
    ) -> Snapshot:
        if not self._can_build(who):
            raise ForbiddenError(
                "Composite builds require reviewer access to the member repositories"
            )
        return self.build(repo_commits)

    def snapshots(self, who: TrustedCallerIdentity) -> list[Snapshot]:
        with Session(self.engine) as db:
            result = []
            for row in db.scalars(select(KbSnapshot).order_by(KbSnapshot.created_at.desc())):
                view = Snapshot.model_validate(row, from_attributes=True)
                view.repo_commits = {
                    r: v for r, v in view.repo_commits.items() if r in allowed_repos(who)
                }
                result.append(view)
            return result

    def expand_search(
        self, who: TrustedCallerIdentity, snapshot_id: str | None, seeds: list[str], hops: int = 2
    ) -> Graph:
        """Expand authorized recall seeds inside one snapshot."""
        with Session(self.engine) as db:
            return graph_query.expand(db, ready_snapshot(db, snapshot_id), who, seeds, hops)

    def graph(
        self, who: TrustedCallerIdentity, snapshot_id: str | None, node_ref: str, hops: int = 1
    ) -> Graph:
        graph = self.expand_search(who, snapshot_id, [node_ref], hops)
        if not graph.nodes:
            raise NotFoundError("KB graph node not found")
        return graph

    def item(
        self,
        who: TrustedCallerIdentity,
        repo: str,
        node: str,
        snapshot_id: str | None,
        *,
        product: str | None = None,
        project: str | None = None,
    ) -> Item:
        # A preview selector narrows the read, not the identity used for a composite build.
        scoped = narrow(who, product, project)
        with Session(self.engine) as db:
            snap = ready_snapshot(db, snapshot_id)
            return items.detail(db, scoped, snap, repo, node, can_build=self._can_build(who))

    def cited_item(
        self,
        who: TrustedCallerIdentity,
        repo: str,
        node: str,
        snapshot: str,
        *,
        product: str,
        project: str,
    ) -> Item:
        with Session(self.engine) as db:
            return cited_item_in(db, who, repo, node, snapshot, product, project)

    def edit(
        self,
        who: TrustedCallerIdentity,
        repo: str,
        node: str,
        snapshot_id: str | None,
        branch: str,
        markdown: str,
        expected_blob_sha: str,
    ) -> GitCommitReceipt:
        with Session(self.engine) as db:
            return items.edit(
                db,
                self.git,
                who,
                ready_snapshot(db, snapshot_id),
                repo,
                node,
                branch,
                markdown,
                expected_blob_sha,
            )

    def promote(
        self,
        who: TrustedCallerIdentity,
        repo: str,
        node: str,
        snapshot_id: str | None,
        markdown: str,
    ) -> PromotionPrReceipt:
        with Session(self.engine) as db:
            return items.promote(
                db, self.git, who, ready_snapshot(db, snapshot_id), repo, node, markdown
            )

    def diff(
        self, who: TrustedCallerIdentity, repo: str, node: str, from_sha: str, to_sha: str
    ) -> str:
        if repo not in self.repo_ids:
            raise NotFoundError("KB repository not found")
        return items.historical_diff(self.git, who, repo, node, from_sha, to_sha)


def cited_item_in(
    db: Session,
    who: TrustedCallerIdentity,
    repo: str,
    node: str,
    snapshot: str,
    product: str,
    project: str,
) -> Item:
    scoped = narrow(who, product, project)
    active = ready_snapshot(db, None)
    item = items.detail(db, scoped, ready_snapshot(db, snapshot), repo, node, can_build=False)
    items.require_agent_citation(db, scoped, item, active.snapshot_id)
    return item


def visible_lineage_case(
    db: Session, snapshot_id: str, lineage: str, caller: TrustedCallerIdentity
) -> bool | None:
    """A missing snapshot has unknown coverage. Apply the Agent read filters to ready ones."""
    try:
        ready_snapshot(db, snapshot_id)
    except NotFoundError:
        return None
    member = KbSnapshotBlob
    case = (
        select(member.node_id)
        .join(KbBlob, graph_query.content_key())
        .where(
            member.snapshot_id == snapshot_id,
            member.node_type == "case",
            graph_query.visible(caller),
            KbBlob.source_lineage_id == lineage,
        )
    )
    return db.scalar(select(case.exists()))
