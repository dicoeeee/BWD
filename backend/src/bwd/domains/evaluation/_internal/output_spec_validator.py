"""Verify the host's archived raw JSON against its bound enterprise field mapping."""

import json
from collections.abc import Callable
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from bwd.kernel.dtos import HostVerificationReceipt, RepoFileRef
from bwd.kernel.enums import ManifestParseStatus
from bwd.ports.storage import ObjectStoragePort

Read = Callable[[str | None], bytes | None]


def evidence_reader(storage: ObjectStoragePort) -> Read:
    @lru_cache(maxsize=256)
    def read(uri: str | None) -> bytes | None:
        if uri:
            try:
                return storage.get_bytes(uri)
            except Exception:
                # Object stores have different not-found, permission and transport errors.
                return None
        return None

    return read


class OutputSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    files_key: str = Field(min_length=1)
    repo_key: str = Field(min_length=1)
    path_key: str = Field(min_length=1)


class Archive(BaseModel):
    """An explicit absent file is a host observation; a failed object read is not."""

    spec_uri: str
    manifest_observation: Literal["present"]
    manifest_uri: str | None = None


def parse_manifest(spec: OutputSpec, raw: bytes | None) -> set[RepoFileRef] | None:
    if raw is None:
        return None
    try:
        entries = json.loads(raw)[spec.files_key]
        if not isinstance(entries, list):
            return None
        return {RepoFileRef(repo_id=e[spec.repo_key], path=e[spec.path_key]) for e in entries}
    except (ValueError, KeyError, TypeError):
        return None


def check_output_spec(
    spec_bytes: bytes, valid: bytes, empty: bytes, expected: set[RepoFileRef]
) -> None:
    spec = OutputSpec.model_validate_json(spec_bytes)
    if (parse_manifest(spec, valid), parse_manifest(spec, empty), parse_manifest(spec, None)) != (
        expected,
        set(),
        None,
    ):
        raise ValueError("Enterprise output spec is incompatible with recorded manifests")


def manifest_parity(receipt: HostVerificationReceipt, read: Read) -> bool | None:
    bundle = read(receipt.artifacts_uri)
    if bundle is None:
        return None
    try:
        metadata = json.loads(bundle)
        if isinstance(metadata, dict) and metadata.get("manifest_observation") == "absent":
            return False
        archive = Archive.model_validate(metadata)
        spec = OutputSpec.model_validate_json(read(archive.spec_uri) or b"")
    except ValueError:
        return None
    raw = read(archive.manifest_uri)
    if raw is None:
        return None
    files = parse_manifest(spec, raw)
    if files is None:
        return False
    expected = ManifestParseStatus.VALID if files else ManifestParseStatus.VALID_EMPTY
    return expected == receipt.manifest_parse_status and files == set(
        receipt.parsed_manifest_files
    ) == set(receipt.actual_modified_files)
