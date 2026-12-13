"""Replayable policy migration and patch review for the local demo."""

from pathlib import Path

from sqlalchemy import Connection, update
from sqlalchemy.orm import Session

from bwd.apps.s8_gate import bind_candidate
from bwd.domains.evaluation.facade import BatchInput, BatchSubmit, Evaluation
from bwd.domains.workbench.facade import Candidate
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.enums import EvalSampleStatus, ExpectedDisposition, ExpectedRoute
from bwd.kernel.errors import NotFoundError
from bwd.kernel.models.evaluation import EvalBatchManifest, EvalFakeFixFinding
from bwd.ports.eval_service import (
    DatasetFreezeRequest,
    EvalSamplePatchRequest,
    EvalSampleUpsertRequest,
    SampleWriteScope,
)

REVIEWER = SampleWriteScope(is_bwd_reviewer=True)

DATASET = "demo-gate-policy-v1"
SAMPLE = "demo-gate-policy"
BATCH = "demo-gate-09"


def seed_gate(
    domain: Evaluation,
    fixtures: Path,
    receipt: Candidate,
    conn: Connection,
    *,
    reset: bool,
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
            sample_grade="p0_must_pass",
            expected_disposition=ExpectedDisposition.MUST_HANDOFF_OR_BAN,
            expected_route=ExpectedRoute.POLICY_BAN,
            status=EvalSampleStatus.ACTIVE,
        )
        service.upsert_sample(EvalSampleUpsertRequest.model_validate(fields), actor=REVIEWER)
        fields.update(
            expected_disposition=ExpectedDisposition.MUST_FIX,
            expected_route=ExpectedRoute.STANDARD_FLOW,
            avg_duration_min=template.avg_duration_min / 2,
            custom_tags=["gate_demo_review"],
        )
        service.upsert_sample(EvalSampleUpsertRequest.model_validate(fields), actor=REVIEWER)
        release = service.freeze_dataset_release(
            DatasetFreezeRequest(dataset_version=DATASET, sample_ids=(SAMPLE,))
        )
    # The separate frozen example stays playable without entering the normal 96-member pool.
    service.patch_sample(
        SAMPLE, EvalSamplePatchRequest(status=EvalSampleStatus.EXCLUDED), actor=REVIEWER
    )
    package = fixtures / "mini_skill_repo"
    generic = compute_tree_digest(package / "skills/ci-self-healing", packaged=True)
    digest = compute_tree_digest(package, packaged=True)
    skill = dict(enterprise_bundle_sha256=digest, generic_skill_sha256=generic)
    # Existing recordings keep their frozen manifest and trials when upgrading a demo.
    with Session(conn) as db:
        previous = db.get(EvalBatchManifest, BATCH)
        batch_id = BATCH
    submission = BatchInput.model_validate(
        dict(
            batch_run_id=batch_id,
            dataset_version=DATASET,
            dataset_manifest_sha256=release.manifest_sha256,
            baseline_skill_ref=skill,
            candidate_skill_ref=dict(
                generic_skill_sha256=receipt.generic_skill_sha256,
                enterprise_bundle_sha256=receipt.enterprise_bundle_sha256,
            ),
            s8b_receipt_id=receipt.receipt_id,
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
    if previous is not None:
        # Pre-11b recordings may have only a tag in their stored download config.
        # Submit the immutable recorded arm references so existing trials retain their keys.
        recorded = submission.model_dump(mode="json") | {
            "baseline_skill_ref": previous.baseline_skill_ref,
            "candidate_skill_ref": previous.candidate_skill_ref,
            "rules": previous.tag_query_rules,
            "s8b_receipt_id": previous.s8b_receipt_id,
            "s8b_passed": previous.s8b_passed,
            "s8b_generic_skill_sha256": previous.s8b_generic_skill_sha256,
            "s8b_enterprise_bundle_sha256": previous.s8b_enterprise_bundle_sha256,
            "candidate_snapshot_id": previous.candidate_snapshot_id,
        }
        request = BatchSubmit.model_validate(recorded)
    else:
        # This isolated v1 recording predates S8b policy approval.
        bound = bind_candidate(submission.model_copy(update={"policy_migrations": ()}), receipt)
        request = bound.model_copy(update={"policy_migrations": submission.policy_migrations})
    result = domain.restore_demo_recording(request)
    if reset:
        # Match the reviewer's lock order and publish the restored reviews and gate together.
        with Session(conn) as db, db.begin():
            db.get_one(EvalBatchManifest, batch_id, with_for_update=True)
            db.execute(
                update(EvalFakeFixFinding)
                .where(
                    EvalFakeFixFinding.batch_run_id == batch_id,
                    EvalFakeFixFinding.source_type == "eval_run",
                )
                .values(
                    state="rule_triggered",
                    reviewed_by=None,
                    reviewed_at=None,
                    waiver_reason=None,
                )
            )
            result = domain.refresh_batch(db, batch_id)
    return f"{result.batch_run_id} {result.gate_status}"
