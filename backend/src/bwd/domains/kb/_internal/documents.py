"""Decode the versioned Markdown, relation declarations and shared vocabulary files."""

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from bwd.kernel.digests import parse_node_ref, validate_access_scope
from bwd.kernel.enums import (
    KbDocType,
    KbEdgeType,
    KbItemStatus,
    KbKnowledgeSubtype,
    KbPitfallSeverity,
    KbScopeLevel,
)
from bwd.kernel.errors import BwdError
from bwd.ports.kb_git import GitBlob

SHARED = "bwd-kb-shared"
CROSS_LINKS = "relations/cross_links.yaml"
META_ID = "META:cross_links"
FOLDERS = {"case": "cases", "knowledge": "knowledge", "pitfall": "pitfalls"}
VOCAB_FILES = {"category": "categories", "tech_entity": "tech_entities", "scope": "scopes"}
DOC_PREFIX = {"case": "CASE-", "knowledge": "KNW-", "pitfall": "PIT-"}
SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
PATTERN = re.compile(r"PAT-[A-Za-z0-9][A-Za-z0-9_.-]*")
SECRET = re.compile(
    r"""(?ix)
    -----BEGIN\s+(?:[A-Z0-9]+\s+)*PRIVATE\s+KEY----- |
    (?a:\b(?:glpat|gldt|glrt|glptt|glcbt)-[\w-]{16,}) |
    \b(?:gh[pousr]_[\w]{16,}|github_pat_[\w]{16,}|AKIA[A-Z0-9]{16}|
         xox[baprs]-[\w-]{10,}|sk-[\w-]{16,}|eyJ[\w-]+\.[\w-]+\.[\w-]+)\b |
    \b(?:https?|ssh|postgres(?:ql)?|mysql|redis)://[^\s/@:]+:[^\s/@]+@ |
    \b(?:proxy-)?authorization["']?\s*[:=]\s*["']?(?:Bearer|Basic)[ \t]+[A-Za-z0-9+/_.=-]+ |
    (?<![\w])(?:[\w-]+[_-])?(?:password|passwd|pwd|token|secret(?:[_-]?key)?|
        api[_-]?key|access[_-]?key|client[_-]?secret|credential)
        ["']?\s*[:=]\s*["']?(?![\s"'$<\[{*])[^\s,"'\]}]+ |
    <(?:password|token|secret)>[^<$\s][^<]*</(?:password|token|secret)>
    """
)


class AdmissionError(BwdError):
    code = "KB_ADMISSION_FAILED"


def scan_secrets(text: str) -> None:
    if SECRET.search(text):
        raise AdmissionError("Plaintext credential in KB source")


class _UniqueKeysLoader(yaml.SafeLoader):  # type: ignore[misc]
    def construct_mapping(self, node: Any, deep: bool = False) -> dict[str, Any]:
        keys = [self.construct_object(k) for k, _ in node.value]
        if not all(isinstance(k, str) for k in keys) or len(keys) != len(set(keys)):
            raise AdmissionError("Expected unique string keys in YAML")
        return dict(super().construct_mapping(node, deep=deep))


def load_yaml(text: str) -> Any:
    try:
        return yaml.load(text, Loader=_UniqueKeysLoader)
    except (yaml.YAMLError, ValueError, RecursionError) as error:
        raise AdmissionError("Invalid KB YAML") from error


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Visibility(Fields):
    status: KbItemStatus
    ai_access: StrictBool
    access_scope: str


class TechEntity(Fields):
    model_config = ConfigDict(extra="allow")
    id: str


class Scope(Fields):
    level: KbScopeLevel
    ref: str


class Document(Visibility):
    id: str
    type: KbDocType
    title: str = Field(min_length=1)
    summary: str
    category: str
    scope: Scope
    tech_entities: list[TechEntity] = []
    subtype: KbKnowledgeSubtype | None = None
    severity: KbPitfallSeverity | None = None
    error_fingerprints: list[str] = []
    pattern_id: str | None = None
    pitfalls: list[str] = []
    related_playbooks: list[str] = []
    derived_from: dict[str, Any] | None = None
    evidence_refs: list[str] = []
    source_lineage_id: str | None = None
    owner: str | None = None
    updated_at: date | str | None = None


class RawEdge(Fields):
    src_ref: str
    edge_type: KbEdgeType
    dst_ref: str
    properties: dict[str, Any] = {}
    weight: float = 1.0


class CrossLinks(Visibility):
    edges: list[RawEdge]


class VocabEntry(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str = Field(min_length=1, pattern=r"^\S+$")
    name: str = Field(min_length=1)
    aliases: list[str] = []
    parent_id: str | None = None
    level: KbScopeLevel | None = None


@dataclass(frozen=True)
class Member:
    file: GitBlob
    fields: Document | CrossLinks
    node_id: str
    node_type: str


def resolve_ref(repo_id: str, ref: str) -> str:
    prefix, local = parse_node_ref(ref if ":" in ref else f"{repo_id}:{ref}")
    return f"{SHARED if prefix == 'shared' else prefix}:{local}"


def decode(file: GitBlob) -> str:
    try:
        source = file.content.decode("utf-8")
    except UnicodeDecodeError as error:
        raise AdmissionError("Expected UTF-8 KB source") from error
    scan_secrets(source)
    return source


def parse_fields[T: BaseModel](schema: type[T], value: Any) -> T:
    try:
        return schema.model_validate(value)
    except ValidationError as error:
        issue = error.errors(include_input=False, include_url=False)[0]
        field = ".".join(map(str, issue["loc"]))
        raise AdmissionError(f"Invalid KB field {field} ({issue['type']})") from error


def parse_document(source: str) -> Document:
    match = re.match(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*\r?(?:\n|\Z)", source, re.M | re.S)
    if not match:
        raise AdmissionError("Missing YAML frontmatter")
    doc = parse_fields(Document, load_yaml(match[1]))
    if not re.fullmatch(DOC_PREFIX[doc.type] + r"[A-Za-z0-9][A-Za-z0-9_.-]*", doc.id):
        raise AdmissionError("Document ID does not match its type")
    if doc.type == "knowledge" and doc.subtype is None:
        raise AdmissionError("Missing knowledge subtype")
    if doc.type == "pitfall" and doc.severity is None:
        raise AdmissionError("Missing pitfall severity")
    return doc


def parse_member(path: str, file: GitBlob) -> Member | None:
    if path == CROSS_LINKS:
        links = parse_fields(CrossLinks, load_yaml(decode(file)))
        member = Member(file, links, META_ID, "meta_cross_links")
    elif path.endswith(".md") and path not in ("README.md", "INDEX.md"):
        doc = parse_document(decode(file))
        if path.partition("/")[0] != FOLDERS[doc.type]:
            raise AdmissionError("Document directory does not match its type")
        member = Member(file, doc, doc.id, doc.type)
    else:
        return None
    try:
        validate_access_scope(member.fields.access_scope)
    except ValueError as error:
        raise AdmissionError("Invalid access_scope") from error
    return member


@dataclass(frozen=True)
class TypedEdge:
    edge: RawEdge
    dst_type: str


def doc_edges(doc: Document) -> list[RawEdge]:
    def edge(kind: KbEdgeType, ref: str, **props: Any) -> RawEdge:
        return RawEdge(src_ref=doc.id, edge_type=kind, dst_ref=ref, properties=props)

    return [
        edge(KbEdgeType.BELONGS_TO_CATEGORY, f"vocab:{doc.category}"),
        edge(KbEdgeType.SCOPED_TO, f"vocab:{doc.scope.ref}"),
        *(
            edge(KbEdgeType.INVOLVES_TECH, f"vocab:{t.id}", **t.model_dump(exclude={"id"}))
            for t in doc.tech_entities
        ),
        *(edge(KbEdgeType.HAS_PITFALL, ref) for ref in doc.pitfalls),
        *(edge(KbEdgeType.GUIDED_BY, ref) for ref in doc.related_playbooks),
        *([edge(KbEdgeType.INSTANCE_OF, f"pat:{doc.pattern_id}")] if doc.pattern_id else []),
    ]
