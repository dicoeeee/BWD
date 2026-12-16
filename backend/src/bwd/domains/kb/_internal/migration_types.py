from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from bwd.kernel.enums import WikiMigrationBatchStatus, WikiMigrationReviewStatus


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product: str = Field(min_length=1)
    sample_size: int = Field(default=1, ge=1)
    reject_threshold: float = Field(default=0.85, gt=0, le=1)


class BatchView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    batch_id: str
    product_id: str
    total_pages: int
    sample_size: int
    sampled_checked: int
    sampled_passed: int
    reject_threshold: float
    status: WikiMigrationBatchStatus


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]
    expected_blob_sha: str | None = Field(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")


class MigrationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    migration_id: str
    batch_id: str
    product_id: str
    wiki_page_id: str
    wiki_revision: str | None
    source_url: str
    source_content_uri: str | None
    source_content_sha256: str
    source_content: str
    source_anchor: str | None
    extracted_edges: list[dict[str, object]]
    confidence: float
    draft_markdown: str
    target_repo_id: str
    target_node_id: str
    target_file_path: str
    target_branch: str | None
    expected_blob_sha: str | None
    last_applied_blob_sha: str | None
    last_applied_commit: str | None
    sampled: bool
    review_status: WikiMigrationReviewStatus


class MigrationDetail(MigrationView):
    current_commit: str
    current_blob_sha: str | None
    current_markdown: str | None
    diff: str


class Draft(BaseModel):
    body: str = Field(min_length=1)
