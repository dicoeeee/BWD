"""Public interface for KB Git admission, candidate builds and versioned graph reads."""

from collections.abc import Mapping

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.digests import validate_repo_id
from bwd.kernel.errors import ForbiddenError, NotFoundError
from bwd.kernel.models.kb import KbSnapshot
from bwd.ports.kb_git import GitCommitReceipt, KbGitPort, PromotionPrReceipt

from ._internal import graph_query, indexer, items
from ._internal.ci_validator import validate_commits
from ._internal.documents import SHARED, AdmissionError
from ._internal.graph_query import allowed_repos, narrow, ready_snapshot
from ._internal.views import Graph, Item, Snapshot

__all__ = [
    "AdmissionError",
    "Graph",
    "Item",
    "KnowledgeBase",
    "Snapshot",
    "narrow",
    "validate_commits",
]


class KnowledgeBase:
    def __init__(
        self, engine: Engine, git: KbGitPort, repo_ids: tuple[str, ...], model_mode: str = "stub"
    ) -> None:
        self.engine = engine
        self.git = git
        self.repo_ids = tuple(validate_repo_id(r) for r in repo_ids)
        if SHARED not in repo_ids or len(set(repo_ids)) != len(repo_ids):
            raise ValueError("Expected unique registered KB repositories including bwd-kb-shared")
        self.model_mode = model_mode

    def build(
        self, repo_commits: Mapping[str, str], *, preserve_confirmed_base: bool = False
    ) -> Snapshot:
        if self.model_mode != "stub":
            raise AdmissionError("The 06 indexer requires the configured 512-dimensional stub")
        return indexer.build(
            self.engine,
            self.git,
            self.repo_ids,
            repo_commits,
            preserve_confirmed_base=preserve_confirmed_base,
        )

    def request_build(
        self, who: TrustedCallerIdentity, repo_commits: Mapping[str, str]
    ) -> Snapshot:
        if not who.is_bwd_reviewer or not set(self.repo_ids) <= allowed_repos(who):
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
        self, who: TrustedCallerIdentity, snapshot_id: str, seeds: list[str], hops: int = 2
    ) -> Graph:
        """Expand authorized recall seeds inside one snapshot."""
        with Session(self.engine) as db:
            return graph_query.expand(db, ready_snapshot(db, snapshot_id), who, seeds, hops)

    def graph(
        self, who: TrustedCallerIdentity, snapshot_id: str, node_ref: str, hops: int = 1
    ) -> Graph:
        graph = self.expand_search(who, snapshot_id, [node_ref], hops)
        if not graph.nodes:
            raise NotFoundError("KB graph node not found")
        return graph

    def item(
        self, who: TrustedCallerIdentity, repo: str, node: str, snapshot_id: str | None
    ) -> Item:
        with Session(self.engine) as db:
            return items.detail(db, who, ready_snapshot(db, snapshot_id), repo, node)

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
