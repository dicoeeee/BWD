from collections import defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import quote, urlencode

import regex  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.digests import parse_node_ref
from bwd.kernel.enums import KbDocType
from bwd.kernel.errors import NotFoundError
from bwd.kernel.models.kb import KbBlob, KbSnapshot
from bwd.kernel.models.kb import KbSnapshotBlob as Member

from . import graph_query
from .documents import SHARED, AdmissionError
from .frontmatter import readable_markdown
from .tool_types import DirectoryEntry, FileEntry, GrepQuery, Listing, Match, Matches, ReadResult
from .views import Graph


def source_url(member: Member) -> str:
    return (
        f"/api/v1/kb/items/{quote(member.repo_id, safe='')}/{quote(member.node_id, safe='')}?"
        + urlencode({"snapshot_id": member.snapshot_id})
    )


def listing(db: Session, snap: KbSnapshot, who: TrustedCallerIdentity, directory: str) -> Listing:
    prefix = directory.strip("/")
    prefix = prefix + "/" if prefix else ""
    rows = db.execute(
        select(
            Member.file_path,
            Member.repo_id,
            Member.node_id,
            Member.node_type,
            KbBlob.title,
            KbBlob.summary,
        )
        .join(KbBlob, graph_query.content_key())
        .where(
            Member.snapshot_id == snap.snapshot_id,
            graph_query.visible(who),
            Member.node_type != "meta_cross_links",
            Member.file_path.startswith(prefix, autoescape=True),
        )
        .order_by(Member.file_path, Member.repo_id)
    )
    entries: list[DirectoryEntry | FileEntry] = []
    dirs = set()
    for path, repo, node, kind, title, summary in rows:
        child, slash, _ = path[len(prefix) :].partition("/")
        if slash:
            if child not in dirs:
                entries.append(DirectoryEntry(file_path=prefix + child + "/"))
                dirs.add(child)
        else:
            entries.append(
                FileEntry(
                    node_ref=f"{repo}:{node}",
                    node_type=KbDocType(kind),
                    file_path=path,
                    title=title,
                    summary=summary,
                )
            )
    return Listing(snapshot_id=snap.snapshot_id, items=entries)


def _matches(
    db: Session, snap: KbSnapshot, who: TrustedCallerIdentity, q: GrepQuery
) -> Iterator[Match]:
    try:
        pattern = regex.compile(q.pattern if q.regex else regex.escape(q.pattern), regex.I)
    except regex.error as exc:
        raise AdmissionError("Invalid grep expression") from exc
    prefix = q.dir.strip("/")
    visible_refs = {
        f"{repo}:{node}"
        for repo, node in db.execute(
            select(Member.repo_id, Member.node_id).where(
                Member.snapshot_id == snap.snapshot_id,
                graph_query.visible(who),
                Member.node_type != "meta_cross_links",
            )
        )
    }
    rows = db.execute(
        select(Member, KbBlob.title, KbBlob.rendered_markdown, KbBlob.frontmatter_json)
        .join(KbBlob, graph_query.content_key())
        .where(
            Member.snapshot_id == snap.snapshot_id,
            graph_query.visible(who),
            Member.node_type != "meta_cross_links",
            Member.file_path.startswith(prefix + "/" if prefix else "", autoescape=True),
        )
        .order_by(Member.repo_id, Member.file_path)
        .execution_options(yield_per=32)
    )
    for row in rows:
        member, title, markdown, fields = row[0], row[1], row[2], row[3]
        lines = readable_markdown(
            member.repo_id, markdown, fields, visible_refs, grep=True
        ).splitlines()
        for i, line in enumerate(lines):
            try:
                found = pattern.search(line, timeout=0.03)
            except TimeoutError as exc:
                raise AdmissionError("Grep expression exceeded its time limit") from exc
            if found:
                # Center long lines on the match and limit each excerpt before serializing.
                pos = max(0, found.start() - 48)
                yield Match(
                    node_ref=f"{member.repo_id}:{member.node_id}",
                    title=title,
                    node_type=KbDocType(member.node_type),
                    file_path=member.file_path,
                    line_number=i + 1,
                    before=lines[i - 1][-160:] if i else None,
                    line=line[pos : pos + 240],
                    after=lines[i + 1][:160] if i + 1 < len(lines) else None,
                )


def grep(
    db: Session, snap: KbSnapshot, who: TrustedCallerIdentity, q: GrepQuery
) -> tuple[Matches, list[str]]:
    result = Matches(snapshot_id=snap.snapshot_id, items=[])
    sizes: dict[str, int] = defaultdict(int)
    for idx, match in enumerate(_matches(db, snap, who, q)):
        if idx < q.offset:
            continue
        result.next_offset = idx
        if len(result.items) == q.limit:
            break
        result.items.append(match)
        # A UTF-8 byte upper bound also bounds byte-fallback tokenizers in either language.
        if len(result.model_dump_json().encode()) > 1490:
            result.items.pop()
            if result.items:
                break
            # Bound a single long multibyte match as well. Never return a cursor
            # to the same oversized item without making progress.
            while len(match.model_dump_json().encode()) > 1260 and any(
                len(text or "") > 1 for text in (match.before, match.after, match.line, match.title)
            ):
                longest = max(
                    ("before", "after", "line", "title"), key=lambda k: len(getattr(match, k) or "")
                )
                text = getattr(match, longest)
                width = max(1, len(text) * 3 // 4)
                setattr(match, longest, text[-width:] if longest == "before" else text[:width])
            if len(match.model_dump_json().encode()) > 1260:
                continue
            result.items.append(match)
        sizes[match.node_ref] += sum(
            len((s or "").encode()) for s in (match.before, match.line, match.after)
        )
    else:
        result.next_offset = None
    return result, [ref for ref, n in sizes.items() if n >= 512]


def read(
    db: Session,
    snap: KbSnapshot,
    who: TrustedCallerIdentity,
    ref: str,
    *,
    graph: Graph | None = None,
) -> ReadResult:
    try:
        repo, node = parse_node_ref(ref)
    except ValueError as exc:
        raise AdmissionError("Invalid KB node_ref") from exc
    repo = SHARED if repo == "shared" else repo
    ref = f"{repo}:{node}"
    row = db.execute(
        select(Member, KbBlob.rendered_markdown, KbBlob.frontmatter_json)
        .join(KbBlob, graph_query.content_key())
        .where(
            Member.snapshot_id == snap.snapshot_id,
            graph_query.visible(who),
            Member.repo_id == repo,
            Member.node_id == node,
            Member.node_type != "meta_cross_links",
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("KB document not found")
    member, markdown, fields = row[0], row[1], row[2]
    graph = graph or graph_query.expand(db, snap, who, [ref], 1)
    markdown = readable_markdown(repo, markdown, fields, {n.node_ref for n in graph.nodes})
    related = {
        e.dst_ref if e.src_ref == ref else e.src_ref: e.edge_type
        for e in graph.edges
        if e.edge_type == "CONFLICTS_WITH" or (e.edge_type == "HAS_PITFALL" and e.src_ref == ref)
    }
    for n in graph.nodes:
        if n.node_ref in related:
            r, k = parse_node_ref(n.node_ref)
            summary = db.scalar(
                select(KbBlob.summary)
                .join(Member, graph_query.content_key())
                .where(
                    Member.snapshot_id == snap.snapshot_id,
                    Member.repo_id == r,
                    Member.node_id == k,
                    graph_query.visible(who),
                )
            )
            markdown += f"\n\n> {related[n.node_ref]} · {n.node_ref} · {n.title}\n> {summary}"
    return ReadResult(
        case_source_id="bwd-kb",
        snapshot_id=snap.snapshot_id,
        node_ref=ref,
        node_type=KbDocType(member.node_type),
        version=member.blob_sha,
        source_url=source_url(member),
        read_at=datetime.now(UTC),
        rendered_markdown=markdown,
        inline_refs=sorted(related),
    )
