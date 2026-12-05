"""Immutable cross-domain facts. JSON serialization keeps file collections as arrays."""

import hashlib
import json
from pathlib import PureWindowsPath
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bwd.kernel.enums import AgentReportOutcome, ExpectedRoute, ManifestParseStatus

Sha256 = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]


class _Evidence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RepoFileRef(_Evidence):
    repo_id: str = Field(min_length=1)
    path: str

    @field_validator("path")
    @classmethod
    def relative_path(cls, value: str) -> str:
        if (
            "\\" in value
            or "\0" in value
            or PureWindowsPath(value).drive
            or any(part in ("", ".", "..") for part in value.split("/"))
        ):
            raise ValueError("Expected a repository-relative POSIX file path")
        return value


class RepoCommitRange(_Evidence):
    repo_id: str = Field(min_length=1)
    failed_sha: str = Field(min_length=1)
    green_sha: str | None = None
    source_head_sha: str | None = None
    merged_sha: str | None = None


class S8bGateEvidence(_Evidence):
    receipt_id: str = Field(min_length=1)
    passed: bool
    generic_skill_sha256: Sha256
    enterprise_bundle_sha256: Sha256


class HostVerificationReceipt(_Evidence):
    receipt_schema_version: Literal["1.0"] = "1.0"
    receipt_digest: str = ""
    actual_enterprise_bundle_sha256: Sha256
    build_exit_code: int | None = None
    unit_test_passed: bool | None = None
    unit_test_count: int | None = None
    baseline_test_count: int | None = None
    same_test_suite_executed: bool
    actual_route: ExpectedRoute | None = None
    agent_outcome: AgentReportOutcome | None = None
    pre_workspace_snapshot_uri: str | None = None
    post_workspace_snapshot_uri: str | None = None
    actual_modified_files: tuple[RepoFileRef, ...]
    parsed_manifest_files: tuple[RepoFileRef, ...]
    manifest_parse_status: ManifestParseStatus
    candidate_diff_sha256: Sha256 | None = None
    candidate_diff_uri: str | None = None
    artifacts_uri: str | None = None

    @model_validator(mode="after")
    def seal_digest(self) -> Self:
        payload = self.model_dump(mode="json", exclude={"receipt_digest"})
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        if "receipt_digest" in self.model_fields_set and self.receipt_digest != digest:
            raise ValueError("Host receipt digest does not match its payload")
        object.__setattr__(self, "receipt_digest", digest)
        return self
