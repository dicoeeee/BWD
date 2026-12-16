from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from bwd.kernel.enums import KbDocType, KbEdgeType, KbItemStatus, KbScopeLevel
from bwd.ports.corp_wiki import WikiSearchHit

from .documents import Scope

Text = Annotated[str, Field(min_length=1, max_length=1024)]
Limit = Annotated[int, Field(ge=1, le=20)]


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product: Text | None = None
    project: Text | None = None
    snapshot_id: Text | None = None


class AgentQuery(Query):
    run_id: Text
    failure_object_key: Text


class SearchFields(BaseModel):
    query: Text
    category: str | None = None
    tech: str | None = None
    node_type: KbDocType | None = None
    limit: Limit = 5
    hops: Literal[1, 2] = 1


class SearchQuery(AgentQuery, SearchFields):
    pass


class HumanGraph(Query):
    node_ref: Text
    hops: Literal[1, 2] = 1


class HumanSearch(Query, SearchFields):
    repo_id: Text | None = None
    scope: KbScopeLevel | None = None
    status: KbItemStatus | None = None
    ai_access: bool | None = None


class ListQuery(AgentQuery):
    dir: str = ""


class GrepQuery(ListQuery):
    pattern: Text
    regex: bool = False
    limit: Limit = 20
    offset: int = Field(default=0, ge=0)


class NodeRead(AgentQuery):
    node_ref: Text


class WikiRead(AgentQuery):
    product: Text
    wiki_page_id: Text


class Neighbors(NodeRead):
    hops: Literal[1, 2] = 1
    edge_types: list[KbEdgeType] | None = None


class WikiQuery(AgentQuery):
    product: Text
    query: Text
    limit: Limit = 3


class Entry(BaseModel):
    node_ref: str
    node_type: KbDocType
    file_path: str
    title: str


class DirectoryEntry(BaseModel):
    file_path: str
    kind: Literal["directory"] = "directory"


class FileEntry(Entry):
    summary: str
    kind: Literal["file"] = "file"


class Listing(BaseModel):
    snapshot_id: str
    items: list[DirectoryEntry | FileEntry]


class Match(Entry):
    line_number: int
    before: str | None
    line: str
    after: str | None


class Matches(BaseModel):
    snapshot_id: str
    items: list[Match]
    next_offset: int | None = None


class Card(FileEntry):
    snapshot_id: str
    version: str
    source_url: str
    scope: Scope
    access_scope: str
    status: KbItemStatus
    ai_access: bool
    match_reason: str
    applicability_hint: str
    pitfall_count: int = 0
    related_playbooks: list[str] = []
    conflict_warnings: list[str] = []


class SearchResults(BaseModel):
    snapshot_id: str
    items: list[Card]
    expanded_node_refs: list[str]


class ReadResult(BaseModel):
    case_source_id: Literal["bwd-kb", "corp-wiki"]
    snapshot_id: str | None
    node_ref: str | None = None
    node_type: KbDocType | None = None
    wiki_page_id: str | None = None
    version: str | None
    source_url: str
    read_at: datetime
    rendered_markdown: str
    inline_refs: list[str] = []


class WikiResults(BaseModel):
    case_source_id: Literal["corp-wiki"] = "corp-wiki"
    snapshot_id: None = None
    items: list[WikiSearchHit]
