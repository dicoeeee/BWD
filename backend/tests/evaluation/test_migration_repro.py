"""A production must-fix baseline carries the admission proof of its exact version."""

import pytest
from eval_fixtures import REVIEWER, sample
from sqlalchemy.orm import Session

from bwd.adapters.mock.eval_service_mock import EvalServiceMock
from bwd.domains.evaluation.facade import BatchSubmit, Evaluation, PreviewRequest
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models.legacy_eval import EvalSample, EvalSampleVersion
from bwd.kernel.settings import ROOT
from bwd.ports.eval_service import DatasetFreezeRequest


@pytest.mark.parametrize(
    "scenario,allowed",
    [
        ("missing-meta", False),
        ("never-verified", False),
        ("failed", False),
        ("different-version-verified", False),
        ("historical-source-lost", False),
        ("verified", True),
    ],
)
def test_migrated_baseline_requires_version_specific_production_repro(
    engine, storage, tmp_path, scenario, allowed
):
    fixture = ROOT / "fixtures/mini_skill_repo"
    service = EvalServiceMock(engine, storage, fixture, tmp_path, 4)
    key = "production"
    base = sample(key, source_task_id="original-task")
    if scenario == "missing-meta":
        base = base.model_copy(update={"repro_env_meta": None})
    baseline = service.upsert_sample(base, actor=REVIEWER)
    if scenario in ("verified", "different-version-verified", "historical-source-lost"):
        assert service.verify_sample_repro(key, baseline.sample_version).verified
    if scenario == "failed":
        service.repro_failed = True
        assert not service.verify_sample_repro(key, baseline.sample_version).verified
        service.repro_failed = False
    if scenario in ("different-version-verified", "historical-source-lost"):
        baseline = service.upsert_sample(
            sample(key, source_task_id="original-task", language="cpp"), actor=REVIEWER
        )

    candidate = service.upsert_sample(
        sample(
            key,
            source_task_id="original-task",
            expected_disposition="must_handoff_or_ban",
            expected_route="policy_ban",
            status="active",
        ),
        actor=REVIEWER,
    )
    # A passing check on the newer head must never authorize an older version.
    assert service.verify_sample_repro(key, candidate.sample_version).verified
    if scenario == "historical-source-lost":
        # Reproduce legacy records where only v1 still holds the original source task.
        with Session(engine) as db, db.begin():
            db.get_one(EvalSample, key).source_task_id = None
            for version in (baseline.sample_version, candidate.sample_version):
                row = db.get_one(EvalSampleVersion, (key, version))
                row.tags_snapshot = {**row.tags_snapshot, "source_task_id": None}

    release = service.freeze_dataset_release(DatasetFreezeRequest(dataset_version="release"))
    query = PreviewRequest(
        dataset_version=release.dataset_version,
        policy_migrations=[
            {
                "sample_id": key,
                "baseline_sample_version": baseline.sample_version,
                "candidate_sample_version": candidate.sample_version,
                "confirmed": True,
            }
        ],
    )
    digest = compute_tree_digest(fixture, packaged=True)
    skill = {"generic_skill_sha256": digest, "enterprise_bundle_sha256": digest}
    body = BatchSubmit(
        batch_run_id="migration",
        dataset_version=release.dataset_version,
        dataset_manifest_sha256=release.manifest_sha256,
        policy_migrations=query.policy_migrations,
        optimization_goal="effectiveness",
        gate_rule_version="v1",
        baseline_skill_ref=skill,
        candidate_skill_ref=skill,
    )
    # A fresh service instance must recover the proof from persistent state.
    domain = Evaluation(
        engine, EvalServiceMock(engine, storage, fixture, tmp_path, 4), storage=storage
    )
    if allowed:
        assert domain.preview(query).paired_runs == domain.create_batch(body).paired_runs == 1
        assert {r.arm: r.actual_sample_version for r in service.list_batch_runs("migration")} == {
            "baseline": baseline.sample_version,
            "candidate": candidate.sample_version,
        }
    else:
        with pytest.raises(ConflictError, match="repro"):
            domain.preview(query)
        with pytest.raises(ConflictError, match="repro"):
            domain.create_batch(body)
        with pytest.raises(NotFoundError):
            domain.get_batch("migration")
        assert service.list_batch_runs("migration") == []
