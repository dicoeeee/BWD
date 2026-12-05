import hashlib
import json

import pytest
from pydantic import ValidationError

from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.dtos import HostVerificationReceipt, RepoCommitRange, RepoFileRef, S8bGateEvidence
from bwd.kernel.errors import BwdError, ConflictError, GitConflictError


def test_trusted_identity_requires_both_grants_for_project() -> None:
    products = {"alpha"}
    caller = TrustedCallerIdentity(
        user_id="alice", allowed_products=products, allowed_projects={"core"}
    )
    products.add("beta")
    assert not caller.is_bwd_reviewer
    assert caller.can_read("internal-public")
    assert caller.can_read("product:alpha")
    assert caller.can_read("project:alpha/core")
    assert not caller.can_read("project:beta/core")
    assert not caller.can_read("project:alpha/other")
    assert not caller.can_read("product:*")
    with pytest.raises(ValidationError):
        caller.is_bwd_reviewer = True
    with pytest.raises(ValidationError):
        TrustedCallerIdentity(user_id=" ")


def test_receipt_round_trip_digest_and_nested_immutability() -> None:
    files = [RepoFileRef(repo_id="r", path="src/构建.xml")]
    receipt = HostVerificationReceipt(
        actual_enterprise_bundle_sha256="a" * 64,
        same_test_suite_executed=True,
        manifest_parse_status="valid",
        actual_modified_files=files,
        parsed_manifest_files=files,
        build_exit_code=0,
    )
    payload = receipt.model_dump(mode="json", exclude={"receipt_digest"})
    expected = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert receipt.receipt_digest == hashlib.sha256(expected.encode()).hexdigest()
    files.clear()
    assert len(receipt.actual_modified_files) == 1
    with pytest.raises(ValidationError):
        receipt.actual_modified_files[0].path = "other"
    assert HostVerificationReceipt.model_validate_json(receipt.model_dump_json()) == receipt
    with pytest.raises(ValidationError):
        HostVerificationReceipt.model_validate(receipt.model_dump() | {"build_exit_code": 1})


def test_other_evidence_is_frozen_and_file_identity_includes_repo() -> None:
    assert len({RepoFileRef(repo_id=r, path="pom.xml") for r in ("one", "two")}) == 2
    change = RepoCommitRange(repo_id="r", failed_sha="abc", source_head_sha="def")
    with pytest.raises(ValidationError):
        change.merged_sha = "123"
    gate = S8bGateEvidence(
        receipt_id="g",
        passed=True,
        generic_skill_sha256="a" * 64,
        enterprise_bundle_sha256="b" * 64,
    )
    with pytest.raises(ValidationError):
        gate.passed = False
    assert isinstance(GitConflictError("stale blob"), (ConflictError, BwdError))


@pytest.mark.parametrize("path", ["", "../x", "a/../b", "/etc/a", "a//b", "C:\\x"])
def test_file_ref_is_repo_relative(path: str) -> None:
    with pytest.raises(ValidationError):
        RepoFileRef(repo_id="r", path=path)
