"""Product import, frozen drafts, deterministic sampling and optimistic Git decisions."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import yaml  # type: ignore[import-untyped]
from sqlalchemy import Engine, exists, func, or_, select
from sqlalchemy.orm import Session

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.errors import ConflictError, ForbiddenError, GitConflictError, NotFoundError
from bwd.kernel.models.kb import KbWikiMigration as Row
from bwd.kernel.models.kb import KbWikiMigrationBatch as Batch
from bwd.ports.agent_runtime import AgentRuntimePort
from bwd.ports.corp_wiki import CorpWikiPort, WikiPageContent
from bwd.ports.kb_git import KbGitPort
from bwd.ports.storage import ObjectStoragePort

from . import migration_git
from .documents import AdmissionError
from .migration_types import (
    BatchRequest,
    BatchView,
    Decision,
    Draft,
    MigrationDetail,
    MigrationView,
)


def reviewer(who: TrustedCallerIdentity) -> None:
    if not who.is_bwd_reviewer:
        raise ForbiddenError("KB migration requires reviewer")


def prior_sha(db: Session, row: Row) -> str | None:
    return db.scalar(
        select(Row.last_applied_blob_sha)
        .where(
            Row.target_repo_id == row.target_repo_id,
            Row.target_node_id == row.target_node_id,
            Row.review_status == "approved",
            Row.last_applied_commit.is_not(None),
            Row.migration_id != row.migration_id,
        )
        .order_by(Row.updated_at.desc(), Row.migration_id.desc())
        .limit(1)
    )


def sample_ids(db: Session, batch: Batch) -> set[str]:
    return set(
        db.scalars(
            select(Row.migration_id)
            .where(Row.batch_id == batch.batch_id)
            .order_by(Row.migration_id)
            .limit(batch.sample_size)
        )
    )


class WikiMigrations:
    def __init__(
        self,
        engine: Engine,
        git: KbGitPort,
        wiki: CorpWikiPort,
        agent: AgentRuntimePort,
        storage: ObjectStoragePort,
        repos: tuple[str, ...],
    ) -> None:
        self.engine = engine
        self.git = git
        self.wiki = wiki
        self.agent = agent
        self.storage = storage
        self.repos = repos

    def create(self, who: TrustedCallerIdentity, q: BatchRequest) -> BatchView:
        reviewer(who)
        if q.product not in who.allowed_products:
            raise ForbiddenError("Product outside caller scope")
        if f"bwd-kb-{q.product}" not in self.repos:
            raise NotFoundError("Product repository not registered")
        with Session(self.engine) as db, db.begin():
            batch = Batch(
                batch_id=uuid4().hex,
                product_id=q.product,
                sample_size=q.sample_size,
                reject_threshold=q.reject_threshold,
            )
            db.add(batch)
            db.flush()
            return BatchView.model_validate(batch)

    def draft(self, page: WikiPageContent, product: str, node: str) -> str:
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.md"
            source.write_text(page.raw_content)
            result = self.agent.run_structured_task(
                "wiki_convert",
                "将 Wiki 原文改写为排查指南正文，保留适用条件、处置和验证方法。",
                [source],
                Draft.model_json_schema(),
            )
        fields = {
            "id": node,
            "type": "knowledge",
            "subtype": "playbook",
            "title": page.title,
            "summary": page.title,
            "category": "build",
            "scope": {"level": "product", "ref": product},
            "status": "draft",
            "ai_access": False,
            "access_scope": f"product:{product}",
            "derived_from": {"type": "wiki", "page_id": page.page_id, "revision": page.revision},
        }
        return (
            "---\n"
            + str(yaml.safe_dump(fields, sort_keys=False, allow_unicode=True))
            + "---\n"
            + Draft.model_validate(result).body
        )

    def pending_batches(self) -> list[str]:
        with Session(self.engine) as db:
            return list(
                db.scalars(
                    select(Batch.batch_id)
                    .where(
                        or_(
                            Batch.status == "importing",
                            (Batch.status == "approved")
                            & exists().where(
                                Row.batch_id == Batch.batch_id,
                                Row.review_status == "approved",
                                Row.last_applied_commit.is_(None),
                            ),
                        )
                    )
                    .order_by(Batch.created_at)
                )
            )

    def populate(self, batch_id: str) -> None:
        with Session(self.engine) as db, db.begin():
            batch = db.get(Batch, batch_id, with_for_update={"skip_locked": True})
            if batch is None or batch.status != "importing":
                return
            product = batch.product_id
            for page_id in sorted({p.page_id for p in self.wiki.list_pages([product])}):
                page = self.wiki.get_page(page_id)
                raw = page.raw_content.encode()
                digest = hashlib.sha256(raw).hexdigest()
                if page.content_sha256 != digest:
                    raise AdmissionError("Wiki source digest mismatch")
                node = "KNW-WIKI-" + hashlib.sha256(page_id.encode()).hexdigest()[:20]
                row = Row(
                    migration_id=uuid4().hex,
                    batch_id=batch_id,
                    product_id=product,
                    wiki_page_id=page_id,
                    wiki_revision=page.revision,
                    source_url=page.url,
                    source_content_uri=self.storage.put_bytes(f"wiki/{product}/{digest}.md", raw),
                    source_content_sha256=digest,
                    target_repo_id=f"bwd-kb-{product}",
                    target_node_id=node,
                    target_file_path=f"knowledge/wiki/{node}.md",
                    target_branch=migration_git.BRANCH,
                    draft_markdown=self.draft(page, product, node),
                    review_status="pending",
                )
                # Freeze the last applied baseline for this draft. Later batches may advance it.
                row.last_applied_blob_sha = prior_sha(db, row)
                current = migration_git.target(self.git, row)[1].get(row.target_file_path)
                if (
                    page.revision
                    and (current.blob_sha if current else None) != row.last_applied_blob_sha
                ):
                    row.review_status = "conflict"
                db.add(row)
                batch.total_pages += 1
            batch.sample_size = min(batch.sample_size, batch.total_pages)
            batch.status = "pending_sampling" if batch.total_pages else "rejected_below_threshold"
            batch.updated_at = func.clock_timestamp()

    def batch(self, who: TrustedCallerIdentity, batch_id: str) -> BatchView:
        with Session(self.engine) as db:
            batch = db.scalar(
                select(Batch).where(
                    Batch.batch_id == batch_id, Batch.product_id.in_(who.allowed_products)
                )
            )
            if not batch:
                raise NotFoundError("Migration batch not found")
            return BatchView.model_validate(batch)

    def view(self, row: Row, sampled: bool) -> MigrationView:
        source = self.storage.get_bytes(row.source_content_uri) if row.source_content_uri else b""
        if (
            row.source_content_uri
            and hashlib.sha256(source).hexdigest() != row.source_content_sha256
        ):
            raise ConflictError("Frozen Wiki source checksum mismatch")
        return MigrationView(
            **{k: getattr(row, k) for k in MigrationView.model_fields if hasattr(row, k)},
            source_content=source.decode(),
            sampled=sampled,
            expected_blob_sha=row.last_applied_blob_sha,
        )

    def list_rows(self, who: TrustedCallerIdentity, batch_id: str | None) -> list[MigrationView]:
        with Session(self.engine) as db:
            stmt = select(Row, Batch).join(Batch).where(Row.product_id.in_(who.allowed_products))
            if batch_id:
                stmt = stmt.where(Row.batch_id == batch_id)
            samples: dict[str, set[str]] = {}
            views = []
            for row, batch in db.execute(stmt.order_by(Batch.created_at, Row.wiki_page_id)):
                if batch.batch_id not in samples:
                    samples[batch.batch_id] = sample_ids(db, batch)
                views.append(self.view(row, row.migration_id in samples[batch.batch_id]))
            return views

    def detail(self, who: TrustedCallerIdentity, migration_id: str) -> MigrationDetail:
        with Session(self.engine) as db:
            row = db.scalar(
                select(Row).where(
                    Row.migration_id == migration_id, Row.product_id.in_(who.allowed_products)
                )
            )
            if not row or row.target_repo_id != f"bwd-kb-{row.product_id}":
                raise NotFoundError("Migration not found")
            batch = db.get_one(Batch, row.batch_id)
            view = self.view(row, row.migration_id in sample_ids(db, batch))
            return migration_git.detail(self.git, row, who, view)

    def decide(self, who: TrustedCallerIdentity, migration_id: str, q: Decision) -> MigrationView:
        reviewer(who)
        with Session(self.engine) as db, db.begin():
            row = db.scalar(
                select(Row)
                .where(Row.migration_id == migration_id, Row.product_id.in_(who.allowed_products))
                .with_for_update()
            )
            if not row:
                raise NotFoundError("Migration not found")
            batch = db.get_one(Batch, row.batch_id, with_for_update=True)
            sampled = row.migration_id in sample_ids(db, batch)
            if (
                batch.status == "rejected_below_threshold"
                or row.review_status == "rejected"
                or (row.review_status == "conflict" and q.decision == "approve")
            ):
                raise ConflictError("Migration is closed or conflicts with the target")
            if not row.wiki_revision and q.decision == "approve":
                raise ConflictError("A Wiki revision is required for approval")
            if row.last_applied_commit:
                if q.decision == "approve" and q.expected_blob_sha == row.last_applied_blob_sha:
                    return self.view(row, sampled)
                raise ConflictError("Already applied")
            if batch.status == "pending_sampling" and not sampled:
                raise ConflictError("Complete the selected sample before reviewing other pages")
            if row.review_status == "approved" and q.decision != "approve":
                raise ConflictError("Sample vote already recorded")
            if q.decision == "approve" and row.review_status == "pending":
                _, tree = migration_git.target(self.git, row)
                current = tree.get(row.target_file_path)
                if (
                    current.blob_sha if current else None
                ) != q.expected_blob_sha or q.expected_blob_sha != row.last_applied_blob_sha:
                    raise GitConflictError("Wiki target changed since import")
                migration_git.validate_draft(self.git, row, tree)
            if batch.status == "pending_sampling" and row.review_status in ("pending", "conflict"):
                batch.sampled_checked += 1
                batch.sampled_passed += int(q.decision == "approve")
                if batch.sampled_checked == batch.sample_size:
                    batch.status = (
                        "approved"
                        if batch.sampled_passed / batch.sample_size >= batch.reject_threshold
                        else "rejected_below_threshold"
                    )
            row.review_status = "approved" if q.decision == "approve" else "rejected"
            row.updated_at = batch.updated_at = func.clock_timestamp()
            if q.decision == "approve" and q.expected_blob_sha != row.last_applied_blob_sha:
                raise GitConflictError("Unexpected Wiki review baseline")
            batch_id = batch.batch_id
            apply = batch.status == "approved"
        if apply:
            self.apply_approved(batch_id)
        with Session(self.engine) as db:
            row = db.get_one(Row, migration_id)
            if q.decision == "approve" and row.review_status == "conflict":
                raise GitConflictError("Wiki target changed before applying the review")
            if apply and q.decision == "approve" and not row.last_applied_commit:
                raise GitConflictError(
                    "Candidate branch advanced during review; retry the decision"
                )
            return self.view(row, sampled)

    def apply_approved(self, batch_id: str) -> None:
        """An approved vote is durable before Git I/O. Workers can finish an interrupted apply."""
        with Session(self.engine) as db:
            ids = list(
                db.scalars(
                    select(Row.migration_id)
                    .join(Batch)
                    .where(
                        Row.batch_id == batch_id,
                        Batch.status == "approved",
                        Row.review_status == "approved",
                        Row.last_applied_commit.is_(None),
                    )
                    .order_by(Row.migration_id)
                )
            )
        for key in ids:
            with Session(self.engine) as db, db.begin():
                row = db.get_one(Row, key, with_for_update=True)
                if row.last_applied_commit or row.review_status != "approved":
                    continue
                migration_git.apply_draft(db, self.git, row)
