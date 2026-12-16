"""Public KB responses. Canonical node refs always include their namespace."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from bwd.kernel.enums import (
    KbDocType,
    KbEdgeType,
    KbGraphNodeType,
    KbSnapshotBuildStatus,
    KbSnapshotType,
    PatternStatus,
)


class RepoCommit(BaseModel):
    commit_sha: str
    indexer_version: str


class Snapshot(BaseModel):
    snapshot_id: str
    repo_commits: dict[str, RepoCommit]
    shared_commit_sha: str
    snapshot_type: KbSnapshotType
    build_status: KbSnapshotBuildStatus
    parent_snapshot_id: str | None
    is_active_release: bool
    created_at: datetime


class GraphNode(BaseModel):
    node_ref: str
    node_type: KbGraphNodeType
    title: str
    aliases: list[str] = []
    parent_id: str | None = None
    meta: dict[str, Any] = {}
    status: PatternStatus | None = None
    occurrences_4w: int | None = None
    skill_id: str | None = None


class GraphEdge(BaseModel):
    edge_id: str
    repo_id: str
    file_path: str
    blob_sha: str
    src_ref: str
    dst_ref: str
    edge_type: KbEdgeType
    properties: dict[str, Any]
    weight: float


class Graph(BaseModel):
    snapshot_id: str
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class Item(BaseModel):
    snapshot_id: str
    repo_id: str
    file_path: str
    node_id: str
    node_ref: str
    node_type: KbDocType
    blob_sha: str
    title: str
    summary: str
    frontmatter: dict[str, Any]
    markdown: str
    can_prepare_emergency_disable: bool = Field(
        description="Reviewer can prepare a disable snapshot for this live AI-readable item."
    )
    agent_product: str | None = Field(
        description="Single product for the Agent preview. Null means shared repositories only."
    )
    agent_markdown: str | None = Field(
        description="Agent preview for agent_product with scoped warnings. Null if hidden."
    )
    graph: Graph
