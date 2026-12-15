"""Project release evidence without altering stored receipts or audit history."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.domains.kb.facade import allowed_repos
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.models import KbSnapshotBlob, KbWikiMigrationBatch, Release

from .types import ReleaseView, Services


def _kb_access(db: Session, who: TrustedCallerIdentity, r: Release, proof: dict[str, Any]) -> bool:
    """A file or node receipt is readable only if every pinned member is readable."""
    repos = allowed_repos(who)
    if r.release_kind == "kb_cold_start":
        key = proof.get("wiki_batch_id")
        batch = db.get(KbWikiMigrationBatch, key) if key else None
        files = proof.get("files")
        if not batch or batch.product_id not in who.allowed_products or not files:
            return False
        repo = "bwd-kb-" + batch.product_id
        for file in files:
            if file.get("repo_id") != repo:
                return False
            scope = db.scalar(
                select(KbSnapshotBlob.access_scope).filter_by(
                    snapshot_id=r.target_snapshot_id,
                    repo_id=repo,
                    file_path=file.get("file_path"),
                    blob_sha=file.get("blob_sha"),
                )
            )
            if not who.can_read(scope):
                return False
        return True
    if r.release_kind == "kb_emergency_disable":
        nodes = proof.get("smoke", {}).get("disabled_nodes")
        if not nodes:
            return False
        for ref in nodes:
            repo, _, node = ref.partition(":")
            if repo not in repos:
                return False
            scope = db.scalar(
                select(KbSnapshotBlob.access_scope).filter_by(
                    snapshot_id=r.target_snapshot_id, repo_id=repo, node_id=node
                )
            )
            if not who.can_read(scope):
                return False
        return True
    if r.release_kind == "rollback":
        key = proof.get("reverted_release_id")
        source = db.get(Release, key) if key else None
        if source and source.release_kind in ("kb_cold_start", "kb_emergency_disable"):
            return _kb_access(db, who, source, source.precondition_receipt_json or {})
    return False


def _pins(payload: dict[str, Any], repos: set[str]) -> dict[str, Any]:
    """Apply the same repository cut to copies of Git evidence nested in audit events."""

    def project_value(value: Any) -> Any:
        if isinstance(value, dict):
            return _pins(value, repos)
        if isinstance(value, list):
            return [project_value(v) for v in value]
        return value

    result = {}
    for key, value in payload.items():
        if key == "repo_commits":
            if isinstance(value, dict):
                result[key] = {k: v for k, v in value.items() if k in repos}
        else:
            result[key] = project_value(value)
    return result


def project(
    db: Session, svc: Services, who: TrustedCallerIdentity, row: Release, data: ReleaseView
) -> ReleaseView:
    proof = data.precondition_receipt_json or {}
    permitted = svc.visible(db, who, row) if row.skill_id else _kb_access(db, who, row, proof)
    if not permitted:
        # Event details and exception messages are free-form. A negative permission
        # check suppresses the entire payload, including unknown and nested fields.
        data.proposal_ids = []
        data.batch_run_id = None
        data.manual_confirm_reason = None
        data.kb_switch_receipt = data.platform_a_receipt = None
        data.target_generic_skill_sha256 = data.target_enterprise_bundle_sha256 = None
        data.precondition_receipt_json = {
            k: proof[k] for k in ("kb_changed", "kb_preserved") if isinstance(proof.get(k), bool)
        }
        if row.release_kind == "rollback" and proof.get("reverted_release_id"):
            data.precondition_receipt_json["reverted_release_id"] = proof["reverted_release_id"]
        for event in data.audit_events:
            event.detail_json = {}
    else:
        repos = allowed_repos(who)
        if proof:
            data.precondition_receipt_json = _pins(proof, repos)
        for event in data.audit_events:
            event.detail_json = _pins(event.detail_json, repos)
    return data
