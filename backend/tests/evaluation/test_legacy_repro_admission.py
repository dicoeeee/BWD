"""An old runner's timestamp alone cannot attest to a migrated baseline's inputs."""

from datetime import UTC, datetime
from urllib.parse import urlsplit

import pytest
from eval_fixtures import sample
from s8_fixtures import bind
from sqlalchemy.orm import Session

from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.models.legacy_eval import EvalSample
from bwd.kernel.settings import ROOT

API = "/api/v1/eval"


@pytest.mark.parametrize(
    "scenario", ["wrong-command", "wrong-fingerprint", "missing-input", "valid"]
)
def test_legacy_timestamp_requires_replay_of_exact_migration_baseline(
    approved_migration, eval_client, demo_targets, scenario
):
    engine, store, bucket = demo_targets
    key = "legacy-production"
    from workbench_fixtures import task

    with Session(engine) as db, db.begin():
        task(db, "production-task")
    request = sample(key, source_task_id="production-task").model_dump(mode="json")
    if scenario == "wrong-command":
        request["repro_env_meta"]["repro_build_cmd"] = "gradle test"
    if scenario == "wrong-fingerprint":
        request["repro_env_meta"]["expected_failure_fingerprint"] = "unrelated diagnosis"
    baseline = eval_client.post(f"{API}/samples", json=request)
    assert baseline.status_code == 200
    # Emulate the earlier verifier that promoted a version merely for having metadata.
    with Session(engine) as db, db.begin():
        owner = db.get_one(EvalSample, key)
        owner.status = "active"
        owner.repro_verified_at = datetime.now(UTC)
    candidate = sample(
        key,
        source_task_id="production-task",
        expected_disposition="must_handoff_or_ban",
        expected_route="policy_ban",
        status="active",
    )
    assert eval_client.post(f"{API}/samples", json=candidate.model_dump(mode="json")).is_success
    release = eval_client.post(f"{API}/datasets/freeze", json={"dataset_version": "ds"}).json()
    verified_candidate = approved_migration(key)
    if scenario == "missing-input":
        uri = baseline.json()["problem_input_uri"]
        store.remove_object(bucket, urlsplit(uri).path.lstrip("/"))
    query = {
        "dataset_version": "ds",
        "policy_migrations": [
            {
                "sample_id": key,
                "baseline_sample_version": 1,
                "candidate_sample_version": 2,
                "confirmed": True,
            }
        ],
    }
    skill_digest = compute_tree_digest(ROOT / "fixtures/mini_skill_repo", packaged=True)
    skill = {"generic_skill_sha256": skill_digest, "enterprise_bundle_sha256": skill_digest}
    submission = dict(
        query,
        batch_run_id="legacy-stamp",
        optimization_goal="effectiveness",
        dataset_manifest_sha256=release["manifest_sha256"],
        gate_rule_version="v1",
        baseline_skill_ref=skill,
        candidate_skill_ref=skill,
    )
    preview = eval_client.post(f"{API}/samples/query", json=query)
    batch = eval_client.post(f"{API}/batches", json=bind(submission, verified_candidate))
    detail = eval_client.get(f"{API}/batches/legacy-stamp")
    if scenario == "valid":
        assert preview.status_code == batch.status_code == detail.status_code == 200
        assert {r["arm"]: r["actual_sample_version"] for r in detail.json()["runs"]} == {
            "baseline": 1,
            "candidate": 2,
        }
    else:
        assert (preview.status_code, batch.status_code, detail.status_code) == (409, 409, 404)
