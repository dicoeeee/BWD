"""Bind the verified workbench candidate before freezing a standard evaluation batch."""

from bwd.domains.evaluation.facade import BatchInput, BatchSubmit
from bwd.domains.workbench.facade import Candidate
from bwd.kernel.errors import ConflictError


def bind_candidate(body: BatchInput, receipt: Candidate) -> BatchSubmit:
    if receipt.skill_id != body.skill_id:
        raise ConflictError("S8b receipt belongs to a different Skill")
    skill = body.candidate_skill_ref
    config = dict(skill.skill_download_config)
    if (
        receipt.receipt_id != body.s8b_receipt_id
        or skill.generic_skill_sha256 != receipt.generic_skill_sha256
        or skill.enterprise_bundle_sha256 != receipt.enterprise_bundle_sha256
        or body.s8b_generic_skill_sha256 not in (None, receipt.generic_skill_sha256)
        or body.s8b_enterprise_bundle_sha256 not in (None, receipt.enterprise_bundle_sha256)
        or body.candidate_snapshot_id not in (None, receipt.candidate_snapshot_id)
        or any(
            config[k] != receipt.candidate_tag
            for k in ("candidate_tag", "tag", "ref")
            if k in config
        )
        or any(config[k] != receipt.candidate_repo for k in ("repo_id", "repo") if k in config)
        or any(
            config[k] != receipt.candidate_commit for k in ("commit", "commit_sha") if k in config
        )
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
            | {"skill_download_config": config | {"candidate_tag": receipt.candidate_tag}},
            policy_migrations=list(migrations.values()),
            rules=[r.model_dump(mode="json") for r in rules],
        )
    )
