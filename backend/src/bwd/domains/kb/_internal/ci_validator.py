"""Static Git admission over complete, pinned trees. No database or live pattern lookup."""

from collections.abc import Mapping
from dataclasses import dataclass, field

from bwd.kernel.digests import parse_node_ref, validate_repo_id
from bwd.kernel.enums import KbEdgeType
from bwd.ports.kb_git import GitBlob, KbGitPort

from .documents import (
    PATTERN,
    SHA,
    SHARED,
    VOCAB_FILES,
    AdmissionError,
    CrossLinks,
    Document,
    Member,
    TypedEdge,
    VocabEntry,
    decode,
    doc_edges,
    load_yaml,
    parse_fields,
    parse_member,
    resolve_ref,
    scan_secrets,
)

DOCS = {"case", "knowledge", "pitfall"}
CASE_KNOWLEDGE = {"case", "knowledge"}
MATRIX = {
    KbEdgeType.INSTANCE_OF: ({"case"}, {"problem_pattern"}),
    KbEdgeType.HAS_PITFALL: (CASE_KNOWLEDGE, {"pitfall"}),
    KbEdgeType.GUIDED_BY: ({"case"}, {"knowledge"}),
    KbEdgeType.INVOLVES_TECH: (DOCS, {"tech_entity"}),
    KbEdgeType.BELONGS_TO_CATEGORY: (DOCS, {"category"}),
    KbEdgeType.SCOPED_TO: (DOCS, {"scope"}),
    KbEdgeType.CONFLICTS_WITH: (CASE_KNOWLEDGE, CASE_KNOWLEDGE),
    KbEdgeType.SUPERSEDES: (CASE_KNOWLEDGE, CASE_KNOWLEDGE),
}
type Trees = dict[str, dict[str, GitBlob]]


def check_commits(commits: Mapping[str, str]) -> None:
    for repo, sha in commits.items():
        try:
            validate_repo_id(repo)
        except ValueError as error:
            raise AdmissionError("Invalid or reserved KB repo_id") from error
        if not SHA.fullmatch(sha):
            raise AdmissionError("Expected an immutable Git commit SHA")


def load_trees(git: KbGitPort, commits: Mapping[str, str]) -> Trees:
    check_commits(commits)
    if SHARED not in commits:
        raise AdmissionError("Missing shared vocabulary commit")
    try:
        return {repo: git.read_tree(repo, sha) for repo, sha in commits.items()}
    except ValueError as error:
        raise AdmissionError("Invalid KB Git tree") from error


def vocabulary(tree: dict[str, GitBlob]) -> dict[str, tuple[str, VocabEntry]]:
    entries = {}
    for kind, name in VOCAB_FILES.items():
        path = f"_meta/{name}.yaml"
        if path not in tree:
            raise AdmissionError(f"Missing {path}")
        raw = load_yaml(decode(tree[path]))
        if not isinstance(raw, list):
            raise AdmissionError(f"Expected a vocabulary list in {path}")
        for row in raw:
            entry = parse_fields(VocabEntry, row)
            if entry.id in entries or (kind == "scope" and entry.level is None):
                raise AdmissionError(f"Duplicate vocabulary ID or missing scope level in {path}")
            entries[entry.id] = (kind, entry)
    for kind, entry in entries.values():
        if entry.parent_id and (
            entry.parent_id not in entries or entries[entry.parent_id][0] != kind
        ):
            raise AdmissionError("Unknown vocabulary parent")
    return entries


@dataclass
class Corpus:
    vocab: dict[str, tuple[str, VocabEntry]]
    members: dict[tuple[str, str], Member] = field(default_factory=dict)
    nodes: dict[str, Member] = field(default_factory=dict)
    edges: dict[str, list[TypedEdge]] = field(default_factory=dict)

    def _endpoint(self, repo: str, ref: str) -> tuple[str, str]:
        try:
            absolute = resolve_ref(repo, ref)
            prefix, node = parse_node_ref(absolute)
        except ValueError as error:
            raise AdmissionError("Invalid edge reference") from error
        if prefix == "pat" and PATTERN.fullmatch(node):
            return prefix, "problem_pattern"
        if prefix == "vocab" and node in self.vocab:
            return prefix, self.vocab[node][0]
        if prefix not in (repo, SHARED):
            raise AdmissionError("Invalid cross-repository or anchor reference")
        if absolute not in self.nodes:
            raise AdmissionError("Unknown referenced document")
        return prefix, self.nodes[absolute].node_type

    def validate_edges(self, repo: str, member: Member) -> list[TypedEdge]:
        data = member.fields
        if isinstance(data, Document):
            scope = self.vocab.get(data.scope.ref)
            if scope is None or scope[0] != "scope" or scope[1].level != data.scope.level:
                raise AdmissionError("Unknown scope or mismatched scope level")
            if data.pattern_id is not None and not PATTERN.fullmatch(data.pattern_id):
                raise AdmissionError("Invalid pattern_id")
            raw = doc_edges(data)
        else:
            raw = data.edges
        typed = []
        for edge in raw:
            if isinstance(data, CrossLinks) and edge.edge_type not in (
                KbEdgeType.CONFLICTS_WITH,
                KbEdgeType.SUPERSEDES,
            ):
                raise AdmissionError("Invalid edge declaration in cross_links.yaml")
            src_repo, src = self._endpoint(repo, edge.src_ref)
            dst_repo, dst = self._endpoint(repo, edge.dst_ref)
            if src_repo == SHARED and dst in DOCS and dst_repo != SHARED:
                raise AdmissionError("A shared document cannot point to a product document")
            sources, targets = MATRIX[edge.edge_type]
            if src not in sources or dst not in targets:
                raise AdmissionError(f"Invalid source or target type for {edge.edge_type}")
            typed.append(TypedEdge(edge, dst))
        return typed


def admit(trees: Trees) -> Corpus:
    corpus = Corpus(vocabulary(trees[SHARED]))
    for repo, tree in trees.items():
        for path, file in tree.items():
            try:
                if repo != SHARED and path.startswith("_meta/"):
                    raise AdmissionError("Only the shared repository owns controlled vocabularies")
                member = parse_member(path, file)
                if member is None:
                    scan_secrets(file.content.decode(errors="ignore"))
                    continue
                ref = f"{repo}:{member.node_id}"
                if ref in corpus.nodes:
                    raise AdmissionError("Duplicate node ID within repository")
                corpus.nodes[ref] = corpus.members[repo, path] = member
            except AdmissionError as error:
                raise AdmissionError(f"{repo}/{path}: {error.message}") from error
    for (repo, path), member in corpus.members.items():
        try:
            # Validate every declaring repo even when the content blob is shared.
            corpus.edges[member.file.blob_sha] = corpus.validate_edges(repo, member)
        except AdmissionError as error:
            raise AdmissionError(f"{repo}/{path}: {error.message}") from error
    return corpus


def validate_commits(git: KbGitPort, repo_commits: Mapping[str, str]) -> Corpus:
    return admit(load_trees(git, repo_commits))
