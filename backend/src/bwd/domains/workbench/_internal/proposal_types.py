"""Public S7–S9 payloads and the data bound to a review."""

from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, Field, StringConstraints, model_validator

from bwd.kernel.dtos import RepoFileRef, Sha256
from bwd.kernel.enums import ExpectedDisposition, ExpectedRoute, ProposalStatus, RiskLevel
from bwd.kernel.skills import RelativePath
from bwd.ports.common import Identifier, Record
from bwd.ports.eval_service import SampleTagRule

from .revision_types import CandidateRevision, DraftOrigin
from .rework_types import ReturnRecord
from .views import WeekKey, WorkbenchWrite


class ManualProposal(WorkbenchWrite):
    target_repo: Identifier
    target_files: tuple[Identifier, ...] = Field(min_length=1)
    base_version: Identifier
    revision_reason: Identifier | None = None
    change_rationale: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1600)]
        | None
    ) = None
    git_diff_text: str | None = None
    week_key: WeekKey | None = None
    pattern_id: str | None = None
    evidence_card_ids: tuple[str, ...] = ()
    recommended_eval_tags: tuple[SampleTagRule, ...] = ()

    @model_validator(mode="after")
    def paths(self) -> Self:
        if not self.revision_reason and not self.git_diff_text:
            raise ValueError("Supply a revision reason or a Diff")
        if len(self.target_files) != len(set(self.target_files)):
            raise ValueError("Declare each target file once")
        for path in self.target_files:
            RepoFileRef(repo_id=self.target_repo, path=path)
            if any(part.startswith(".") for part in path.split("/")):
                raise ValueError("Invalid target path")
        return self


class VersionPair(Record):
    sample_id: Identifier
    baseline_sample_version: int = Field(ge=1)
    candidate_sample_version: int = Field(ge=1)


class Review(WorkbenchWrite):
    expected_revision: int | None = Field(default=None, ge=0)
    action: Literal["approve", "edit", "reject"]
    expected_diff_sha256: Sha256 | None = None
    expected_s8a_receipt_id: str | None = None
    git_diff_text: str | None = None
    reviewer_note: str | None = None
    confirmed_clause_ids: tuple[str, ...] = ()
    confirmed_migration_ids: tuple[str, ...] = ()
    migration_versions: tuple[VersionPair, ...] = ()

    @model_validator(mode="after")
    def check_edit(self) -> Self:
        if self.action == "edit" and not self.git_diff_text:
            raise ValueError("Editing requires a replacement Diff")
        return self


class Migration(BaseModel):
    sample_id: str
    baseline_sample_version: int
    candidate_sample_version: int
    old_expected_disposition: ExpectedDisposition
    new_expected_disposition: ExpectedDisposition
    old_expected_route: ExpectedRoute
    new_expected_route: ExpectedRoute
    confirmed: bool = False


class EvidenceCard(BaseModel):
    card_id: str
    healing_task_id: str
    round_numbers: list[int]
    evidence_kinds: list[str]
    primary_category: str
    attribution_type: str
    root_cause: str


class ProposalView(BaseModel):
    latest_return: ReturnRecord | None = None
    revision: int = 0
    draft_origin: DraftOrigin | None = None
    historical_rationale: bool = False
    skill_id: str
    proposal_id: str
    pattern_id: str | None
    week_key: WeekKey
    status: ProposalStatus
    title: str
    change_rationale: str | None = None
    improvement_layer: str
    target_repo: str
    base_version: str
    target_files: list[str]
    git_diff_text: str
    diff_sha256: str
    risk_level: RiskLevel
    recommended_eval_tags: list[SampleTagRule]
    evidence_cards: list[EvidenceCard]
    modifies_profile_disposition: bool
    affected_eval_sample_ids: list[str]
    policy_migrations: list[Migration]
    s8a_receipt_id: str | None
    blocking_error: str | None
    spec_review_items: list[dict[str, Any]]
    reviewer_note: str | None


class Candidate(BaseModel):
    returned_for_rework: bool = False
    proposal_revisions: list[CandidateRevision] = Field(default_factory=list)
    package_root: RelativePath
    skill_id: str
    receipt_id: str
    candidate_tag: str
    candidate_repo: str
    candidate_commit: str
    generic_skill_sha256: Sha256
    enterprise_bundle_sha256: Sha256
    candidate_snapshot_id: str | None
    proposal_ids: list[str]
    recommended_eval_tags: list[SampleTagRule]
    policy_migrations: list[Migration]


class ConfigFile(BaseModel):
    target_repo: str
    path: str
    base_version: str
    content: str


class Verify(WorkbenchWrite):
    proposal_ids: tuple[Identifier, ...] = Field(min_length=1)


class PipelineRun(WorkbenchWrite):
    week_key: WeekKey
