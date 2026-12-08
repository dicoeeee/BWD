"""Replayable policy migration and patch review for the local demo."""

from pathlib import Path

from sqlalchemy import Connection, update
from sqlalchemy.orm import Session

from bwd.domains.evaluation.facade import BatchSubmit, Evaluation
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.enums import EvalSampleStatus, ExpectedDisposition, ExpectedRoute
from bwd.kernel.errors import NotFoundError
from bwd.kernel.models.evaluation import EvalBatchManifest, EvalFakeFixFinding
from bwd.ports.eval_service import (
    DatasetFreezeRequest,
    EvalSamplePatchRequest,
    EvalSampleUpsertRequest,
)

DATASET = "demo-gate-policy-v1"
SAMPLE = "demo-gate-policy"
BATCH = "demo-gate-09"


def seed_gate(
    domain: Evaluation, fixtures: Path, reset_connection: Connection | None = None
) -> str:
    service = domain.service
    try:
        release = service.get_dataset_release(DATASET)
    except NotFoundError:
        template = service.get_sample_version("demo-eval-001", 1)
        fields = template.model_dump(exclude={"repro_verified", "sample_version", "content_sha256"})
        fields["scoring_spec_json"] = {
            k: v
            for k, v in template.scoring_spec_json.items()
            if k not in ("expected_route", "expected_disposition")
        }
        fields.update(
            sample_id=SAMPLE,
            lineage_id="lin_demo_gate_migration",
            custom_tags=["gate_demo"],
            is_must_pass=True,
            expected_disposition=ExpectedDisposition.MUST_HANDOFF_OR_BAN,
            expected_route=ExpectedRoute.POLICY_BAN,
            status=EvalSampleStatus.ACTIVE,
        )
        service.upsert_sample(EvalSampleUpsertRequest.model_validate(fields))
        fields.update(
            expected_disposition=ExpectedDisposition.MUST_FIX,
            expected_route=ExpectedRoute.STANDARD_FLOW,
            avg_duration_min=template.avg_duration_min / 2,
            custom_tags=["gate_demo_review"],
        )
        service.upsert_sample(EvalSampleUpsertRequest.model_validate(fields))
        release = service.freeze_dataset_release(
            DatasetFreezeRequest(dataset_version=DATASET, sample_ids=(SAMPLE,))
        )
    # The separate frozen example stays playable without entering the normal 96-member pool.
    service.patch_sample(SAMPLE, EvalSamplePatchRequest(status=EvalSampleStatus.EXCLUDED))
    package = fixtures / "mini_skill_repo"
    generic = compute_tree_digest(package / "skills/ci-self-healing", packaged=True)
    digest = compute_tree_digest(package, packaged=True)
    skill = dict(enterprise_bundle_sha256=digest, generic_skill_sha256=generic)
    result = domain.create_batch(
        BatchSubmit.model_validate(
            dict(
                batch_run_id=BATCH,
                dataset_version=DATASET,
                dataset_manifest_sha256=release.manifest_sha256,
                baseline_skill_ref=skill,
                candidate_skill_ref=skill,
                s8b_passed=True,
                s8b_receipt_id="fixture-s8b-" + digest,
                s8b_generic_skill_sha256=generic,
                s8b_enterprise_bundle_sha256=digest,
                gate_rule_version="v1",
                optimization_goal="efficiency",
                policy_migrations=[
                    dict(
                        sample_id=SAMPLE,
                        baseline_sample_version=1,
                        candidate_sample_version=release.sample_manifest[0].sample_version,
                        confirmed=True,
                    )
                ],
            )
        )
    )
    if reset_connection is not None:
        # Match the reviewer's lock order and publish the restored reviews and gate together.
        with Session(reset_connection) as db, db.begin():
            db.get_one(EvalBatchManifest, BATCH, with_for_update=True)
            db.execute(
                update(EvalFakeFixFinding)
                .where(
                    EvalFakeFixFinding.batch_run_id == BATCH,
                    EvalFakeFixFinding.source_type == "eval_run",
                )
                .values(
                    state="rule_triggered", reviewed_by=None, reviewed_at=None, waiver_reason=None
                )
            )
            result = domain.refresh_batch(db, BATCH)
    return f"{result.batch_run_id} {result.gate_status}"
