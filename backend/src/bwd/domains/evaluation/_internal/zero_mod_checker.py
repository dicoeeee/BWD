"""Compare trusted host snapshots of the controlled source in every repository."""

import json
from typing import Annotated

from pydantic import BaseModel, Field

from bwd.kernel.dtos import HostVerificationReceipt, Sha256

from .output_spec_validator import Read


class RepositorySnapshot(BaseModel):
    repo_id: str = Field(min_length=1)
    head: Annotated[str, Field(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")]
    index_digest: Sha256
    diff_head: Sha256
    status_porcelain: list[str]
    source_fingerprints: dict[str, Sha256]
    source_modes: dict[str, Annotated[int, Field(strict=True, ge=0, le=0o177777)]] | None = None


def _repos(raw: bytes | None) -> dict[str, RepositorySnapshot | None]:
    try:
        body = json.loads(raw or b"")
    except ValueError:
        return {}
    # v1 hosts may emit a single repository object directly.
    rows = body.get("repos", [body]) if isinstance(body, dict) else body
    if not isinstance(rows, list):
        return {}
    result: dict[str, RepositorySnapshot | None] = {}
    for row in rows:
        repo_id = row.get("repo_id") if isinstance(row, dict) else None
        if not isinstance(repo_id, str):
            result[""] = None
        elif repo_id in result:
            result[repo_id] = None  # A duplicate cannot attest to this repository.
        else:
            try:
                result[repo_id] = RepositorySnapshot.model_validate(row)
            except ValueError:
                result[repo_id] = None
    return result


def zero_mod(receipt: HostVerificationReceipt, read: Read) -> tuple[bool | None, bool]:
    """Return the verdict and whether every controlled repository could be compared."""
    before = _repos(read(receipt.pre_workspace_snapshot_uri))
    after = _repos(read(receipt.post_workspace_snapshot_uri))
    complete = bool(before) and before.keys() == after.keys()
    modified = bool(receipt.actual_modified_files)
    for repo in before.keys() | after.keys():
        left, right = before.get(repo), after.get(repo)
        if left is None or right is None:
            complete = False
            continue
        # Legacy v1 snapshots have all the same content/Git facts but no POSIX mode map.
        content_only = {"source_modes": None}
        if left.model_copy(update=content_only) != right.model_copy(update=content_only):
            modified = True
        a, b = left.source_modes, right.source_modes
        if a is None and b is None:
            continue
        if a is None or b is None:
            complete = False
            continue
        if (
            a.keys() != left.source_fingerprints.keys()
            or b.keys() != right.source_fingerprints.keys()
        ):
            complete = False
        if any(a[path] != b[path] for path in a.keys() & b.keys()):
            modified = True
    if modified:
        return False, complete
    return (True if complete else None), complete
