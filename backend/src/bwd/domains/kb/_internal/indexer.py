"""Compose repository updates under one PostgreSQL lock and publish members atomically."""

import hashlib
import json
from collections.abc import Mapping

from sqlalchemy import Engine, delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models import (
    KbBlob,
    KbBlobEdge,
    KbSnapshot,
    KbSnapshotBlob,
    KbVocabSnapshot,
    SyncCursor,
)
from bwd.ports.kb_git import KbGitPort

from .ci_validator import Corpus, check_commits, validate_commits
from .documents import SHARED, AdmissionError, Document, Member
from .embedding import STUB_VERSION, Models
from .views import Snapshot

INDEXER_VERSION = STUB_VERSION
STUB_MODELS = Models()
COMPOSITION_CURSOR = "kb.compose"


def commits_digest(commits: Mapping[str, str], version: str) -> str:
    rows = [(repo, commits[repo], version) for repo in sorted(commits)]
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def _store_blob(db: Session, member: Member, corpus: Corpus, version: str, models: Models) -> None:
    fields = member.fields
    doc = fields if isinstance(fields, Document) else None
    fingerprints = doc.error_fingerprints if doc else []
    source = member.file.content.decode()
    statement = insert(KbBlob).values(
        blob_sha=member.file.blob_sha,
        indexer_version=version,
        node_type=member.node_type,
        subtype=doc.subtype if doc else None,
        title=doc.title if doc else "",
        summary=doc.summary if doc else "",
        rendered_markdown=source,
        frontmatter_json=fields.model_dump(mode="json", exclude_unset=True),
        category_code=doc.category if doc else None,
        scope_level=doc.scope.level if doc else None,
        scope_ref=doc.scope.ref if doc else None,
        status=fields.status,
        ai_access=fields.ai_access,
        access_scope=fields.access_scope,
        source_lineage_id=doc.source_lineage_id if doc else None,
        error_fingerprints=fingerprints,
        fingerprint_text="\n".join(fingerprints),
        fts_tsv=func.to_tsvector("simple", source) if doc else None,
        summary_embedding=models.embed(doc.summary) if doc else None,
    )
    inserted = db.scalar(statement.on_conflict_do_nothing().returning(KbBlob.blob_sha))
    if inserted is not None:
        for seq, typed in enumerate(corpus.edges[inserted]):
            db.add(
                KbBlobEdge(
                    blob_sha=inserted,
                    indexer_version=version,
                    edge_seq=seq,
                    dst_node_type=typed.dst_type,
                    **typed.edge.model_dump(mode="json"),
                )
            )


def _populate(
    db: Session, snapshot: KbSnapshot, corpus: Corpus, version: str, models: Models
) -> None:
    for kind, entry in corpus.vocab.values():
        db.execute(
            insert(KbVocabSnapshot)
            .values(
                shared_commit_sha=snapshot.shared_commit_sha,
                node_id=entry.id,
                node_type=kind,
                name=entry.name,
                aliases=entry.aliases,
                parent_id=entry.parent_id,
                meta=entry.model_dump(
                    mode="json", exclude_none=True, exclude={"id", "name", "aliases", "parent_id"}
                ),
            )
            .on_conflict_do_nothing()
        )
    blobs = {member.file.blob_sha: member for member in corpus.members.values()}
    existing = set(
        db.scalars(
            select(KbBlob.blob_sha).where(
                KbBlob.indexer_version == version,
                KbBlob.blob_sha.in_(blobs.keys()),
            )
        )
    )
    for sha, member in blobs.items():
        if sha not in existing:
            _store_blob(db, member, corpus, version, models)
    db.add_all(
        [
            KbSnapshotBlob(
                snapshot_id=snapshot.snapshot_id,
                repo_id=repo,
                file_path=path,
                node_id=member.node_id,
                node_type=member.node_type,
                blob_sha=member.file.blob_sha,
                indexer_version=version,
                status=member.fields.status,
                ai_access=member.fields.ai_access,
                access_scope=member.fields.access_scope,
            )
            for (repo, path), member in corpus.members.items()
        ]
    )
    db.flush()  # FK / unique constraints and all raw edges precede the ready transition.


def _confirmed_base(db: Session) -> KbSnapshot | None:
    checkpoint = db.get(SyncCursor, COMPOSITION_CURSOR)
    if checkpoint is not None:
        if checkpoint.cursor is None:
            return None
        return db.scalars(
            select(KbSnapshot).where(
                KbSnapshot.snapshot_id == checkpoint.cursor,
                KbSnapshot.build_status == "ready",
            )
        ).one()

    # Older databases have only snapshot ancestry. Use their previous ready tip to bootstrap.
    child = aliased(KbSnapshot)
    return db.scalar(
        select(KbSnapshot)
        .where(
            KbSnapshot.build_status == "ready",
            ~exists().where(
                child.parent_snapshot_id == KbSnapshot.snapshot_id, child.build_status == "ready"
            ),
        )
        .order_by(KbSnapshot.created_at.desc(), KbSnapshot.snapshot_id)
        .limit(1)
    )


def _confirm_ready(db: Session, snapshot_id: str) -> None:
    statement = insert(SyncCursor).values(
        job_name=COMPOSITION_CURSOR, cursor=snapshot_id, updated_at=func.clock_timestamp()
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[SyncCursor.job_name],
            set_={"cursor": statement.excluded.cursor, "updated_at": statement.excluded.updated_at},
            where=SyncCursor.cursor.is_distinct_from(snapshot_id),
        )
    )


def _initialize_seed_base(
    db: Session, git: KbGitPort, previous: KbSnapshot | None, fixture_id: str
) -> None:
    """Called under the compose lock. A normal seed only initializes a missing cursor."""
    checkpoint = db.get(SyncCursor, COMPOSITION_CURSOR)
    if checkpoint is not None and checkpoint.cursor is not None:
        return
    if previous is not None and previous.snapshot_id != fixture_id:
        # Preserve the effective tip of a pre-cursor database if it still passes admission.
        pins = {repo: pin["commit_sha"] for repo, pin in previous.repo_commits.items()}
        try:
            validate_commits(git, pins)
        except (AdmissionError, NotFoundError):
            # No confirmed cursor exists. The admitted fixture can bootstrap this database.
            pass
        else:
            _confirm_ready(db, previous.snapshot_id)
            return
    _confirm_ready(db, fixture_id)


def _compose_commits(
    git: KbGitPort,
    registry: tuple[str, ...],
    changes: Mapping[str, str],
    parent: KbSnapshot | None,
) -> dict[str, str]:
    commits = {}
    for repo in sorted(registry):
        if repo in changes:
            commits[repo] = changes[repo]
        elif changes and parent is not None and repo in parent.repo_commits:
            commits[repo] = parent.repo_commits[repo]["commit_sha"]
        else:
            commits[repo] = git.resolve_commit(repo, "refs/heads/main")
    check_commits(commits)
    return commits


def _claim(
    db: Session, commits: dict[str, str], version: str, parent: KbSnapshot | None
) -> KbSnapshot:
    digest = commits_digest(commits, version)
    snapshot = db.scalar(select(KbSnapshot).where(KbSnapshot.repo_commits_digest == digest))
    if snapshot is not None and snapshot.build_status == "ready":
        return snapshot
    if snapshot is None:
        snapshot = KbSnapshot(
            snapshot_id=f"kb-{digest}",
            repo_commits_digest=digest,
            repo_commits={
                r: {"commit_sha": sha, "indexer_version": version} for r, sha in commits.items()
            },
            shared_commit_sha=commits[SHARED],
            snapshot_type="candidate",
            created_at=func.clock_timestamp(),
        )
        db.add(snapshot)
    snapshot.parent_snapshot_id = parent.snapshot_id if parent else None
    snapshot.build_status, snapshot.build_error = "building", None
    db.flush()
    db.execute(delete(KbSnapshotBlob).where(KbSnapshotBlob.snapshot_id == snapshot.snapshot_id))
    return snapshot


def build(
    engine: Engine,
    git: KbGitPort,
    registry: tuple[str, ...],
    changes: Mapping[str, str],
    version: str = INDEXER_VERSION,
    *,
    preserve_confirmed_base: bool = False,
    expected_base: Mapping[str, str] | None = None,
    models: Models = STUB_MODELS,
) -> Snapshot:
    check_commits(changes)
    if not changes.keys() <= set(registry):
        raise AdmissionError("Unregistered KB repository")
    # Pin one physical connection across the durable claim and the atomic content transaction.
    # Serializing base selection prevents independent product updates from losing each other.
    lock = func.hashtext("bwd:kb:compose")
    with engine.connect() as conn, Session(conn, expire_on_commit=False) as db:
        try:
            with db.begin():
                db.execute(select(func.pg_advisory_lock(lock)))
            # Read the confirmed base in a transaction started after lock acquisition.
            with db.begin():
                parent = _confirmed_base(db)
                if expected_base is not None:
                    current = {
                        repo: parent.repo_commits[repo]["commit_sha"]
                        if parent and repo in parent.repo_commits
                        else git.resolve_commit(repo, "refs/heads/main")
                        for repo in registry
                    }
                    if current != expected_base:
                        raise ConflictError("KB base changed while checking the approved proposals")
                    # Record the pre-candidate base before creating the first ready candidate.
                    # A NULL cursor represents a fresh database whose base is still Git main.
                    if db.get(SyncCursor, COMPOSITION_CURSOR) is None:
                        db.add(
                            SyncCursor(
                                job_name=COMPOSITION_CURSOR,
                                cursor=parent.snapshot_id if parent else None,
                            )
                        )
                commits = _compose_commits(git, registry, changes, parent)
                snapshot = _claim(db, commits, version, parent)
            snapshot_id = snapshot.snapshot_id
            needs_index = snapshot.build_status != "ready"
            try:
                with db.begin():
                    # A ready row can predate today's admission rules. Validate the exact
                    # requested trees even when reusing their materialized snapshot.
                    corpus = validate_commits(git, commits)
                    if needs_index:
                        _populate(db, snapshot, corpus, version, models)
                        snapshot.build_status = "ready"
                    if preserve_confirmed_base:
                        _initialize_seed_base(db, git, parent, snapshot_id)
                    elif expected_base is None:
                        _confirm_ready(db, snapshot_id)
            except Exception as error:
                # A disconnected worker leaves a reclaimable building row. A replacement
                # connection no longer owns this lock and must not change another build.
                if needs_index and not conn.invalidated:
                    message = (
                        error.message if isinstance(error, AdmissionError) else type(error).__name__
                    )
                    with db.begin():
                        db.execute(
                            update(KbSnapshot)
                            .where(KbSnapshot.snapshot_id == snapshot_id)
                            .values(build_status="failed", build_error=message)
                        )
                raise
            return Snapshot.model_validate(snapshot, from_attributes=True)
        finally:
            if not conn.invalidated:
                try:
                    with db.begin():
                        db.execute(select(func.pg_advisory_unlock(lock)))
                except BaseException:
                    conn.invalidate()  # never return a possibly locked connection to the pool
                    raise
