"""Bind the verified workbench candidate before freezing a standard evaluation batch."""

from bwd.domains.evaluation.facade import BatchInput, BatchManifest, BatchSubmit
from bwd.domains.workbench.facade import Candidate
from bwd.kernel.errors import ConflictError


def _coordinates(receipt: Candidate) -> dict[str, str]:
    return receipt.model_dump(
        include={"candidate_repo", "candidate_tag", "candidate_commit", "package_root"}
    )


def historical_coordinates(manifest: BatchManifest, receipt: Candidate) -> dict[str, str]:
    ref = manifest.candidate_skill_ref
    if not (
        manifest.s8b_passed
        and manifest.skill_id == receipt.skill_id
        and manifest.s8b_receipt_id == receipt.receipt_id
        and manifest.candidate_snapshot_id == receipt.candidate_snapshot_id
        and manifest.s8b_generic_skill_sha256
        == ref.get("generic_skill_sha256")
        == receipt.generic_skill_sha256
        and manifest.s8b_enterprise_bundle_sha256
        == ref.get("enterprise_bundle_sha256")
        == receipt.enterprise_bundle_sha256
        and ref.get("skill_download_config") == {"candidate_tag": receipt.candidate_tag}
    ):
        raise ConflictError("Frozen candidate differs from historical S8b receipt")
    return _coordinates(receipt)


def bind_candidate(body: BatchInput, receipt: Candidate) -> BatchSubmit:
    if receipt.skill_id != body.skill_id:
        raise ConflictError("S8b receipt belongs to a different Skill")
    skill = body.candidate_skill_ref
    config = dict(skill.skill_download_config)
    coordinates = _coordinates(receipt)
    expected = coordinates | {
        "repo": receipt.candidate_repo,
        "repo_id": receipt.candidate_repo,
        "tag": receipt.candidate_tag,
        "ref": receipt.candidate_tag,
        "commit": receipt.candidate_commit,
        "commit_sha": receipt.candidate_commit,
    }
    if (
        receipt.receipt_id != body.s8b_receipt_id
        or skill.generic_skill_sha256 != receipt.generic_skill_sha256
        or skill.enterprise_bundle_sha256 != receipt.enterprise_bundle_sha256
        or body.s8b_generic_skill_sha256 not in (None, receipt.generic_skill_sha256)
        or body.s8b_enterprise_bundle_sha256 not in (None, receipt.enterprise_bundle_sha256)
        or body.candidate_snapshot_id not in (None, receipt.candidate_snapshot_id)
        or any(config[k] != expected[k] for k in config.keys() & expected.keys())
        or "bundle_archive_path" in config
    ):
        raise ConflictError("Candidate identity, snapshot or digest differs from the S8b receipt")
    rules = (
        list(body.rules)
        if "rules" in body.model_fields_set or not receipt.recommended_eval_tags
        else []
    )
    for rule in receipt.recommended_eval_tags:
        if rule not in rules:
            rules.append(rule)
    migrations = {m.sample_id: m.model_dump(mode="json") for m in body.policy_migrations}
    if len(migrations) != len(body.policy_migrations):
        raise ConflictError("Duplicate policy migration")
    if body.is_standard_release and "policy_migrations" in body.model_fields_set:
        if migrations.keys() != {m.sample_id for m in receipt.policy_migrations}:
            raise ConflictError("Policy migrations must exactly match the approved S8b receipt")
    for m in receipt.policy_migrations:
        data = m.model_dump(
            include={
                "sample_id",
                "baseline_sample_version",
                "candidate_sample_version",
                "confirmed",
            }
        )
        if not m.confirmed or migrations.setdefault(m.sample_id, data) != data:
            raise ConflictError("Candidate policy migrations differ from the approved version pair")
    return BatchSubmit.model_validate(
        body.model_dump(mode="json")
        | dict(
            s8b_passed=True,
            s8b_generic_skill_sha256=receipt.generic_skill_sha256,
            s8b_enterprise_bundle_sha256=receipt.enterprise_bundle_sha256,
            candidate_snapshot_id=receipt.candidate_snapshot_id,
            candidate_skill_ref=skill.model_dump(mode="json")
            | {"skill_download_config": config | coordinates},
            policy_migrations=list(migrations.values()),
            rules=[r.model_dump(mode="json") for r in rules],
        )
    )
