"""Verify capacity against the durations of the versions actually dispatched by each arm."""

import math

import pytest
from eval_fixtures import sample

from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.settings import ROOT

API = "/api/v1/eval"


@pytest.mark.parametrize(
    ("old_minutes", "new_minutes", "requested_repeats", "ordinary_repeats"),
    [(80, 10, 5, 3), (5, 35, 1, 4)],
    ids=("slow-baseline-bounds-p95", "total-load-bounds-p95"),
)
def test_migration_capacity_matches_dispatched_arms(
    approved_migration, eval_client, old_minutes, new_minutes, requested_repeats, ordinary_repeats
):
    def post(path, data):
        response = eval_client.post(f"{API}/{path}", json=data)
        assert response.is_success, response.text
        return response.json()

    initial = sample(
        "migrated",
        eval_category_code="build/toolchain",
        expected_disposition="must_handoff_or_ban",
        expected_route="policy_ban",
        avg_duration_min=old_minutes,
        status="active",
    )
    v1 = post("samples", initial.model_dump(mode="json"))
    v2 = post(
        "samples",
        sample(
            "migrated",
            eval_category_code="build/toolchain",
            avg_duration_min=new_minutes,
            status="active",
        ).model_dump(mode="json"),
    )
    post(
        "samples", sample("ordinary", avg_duration_min=20, status="active").model_dump(mode="json")
    )
    release = post("datasets/freeze", {"dataset_version": "capacity"})
    query = {
        "dataset_version": release["dataset_version"],
        "is_standard_release": True,
        "rules": [
            {"filters": {"sample_id": "migrated"}, "repeats": requested_repeats},
            {"filters": {"sample_id": "ordinary"}, "repeats": ordinary_repeats},
        ],
        "policy_migrations": [
            {
                "sample_id": "migrated",
                "confirmed": True,
                "baseline_sample_version": v1["sample_version"],
                "candidate_sample_version": v2["sample_version"],
            }
        ],
    }
    verified_candidate = approved_migration("migrated", to_fix=True)
    preview = post("samples/query", query)
    digest = compute_tree_digest(ROOT / "fixtures/mini_skill_repo", packaged=True)
    skill = {"generic_skill_sha256": digest, "enterprise_bundle_sha256": digest}
    manifest = post(
        "batches",
        dict(
            query,
            batch_run_id="measured",
            dataset_manifest_sha256=release["manifest_sha256"],
            gate_rule_version="v1",
            optimization_goal="efficiency",
            baseline_skill_ref=skill,
            candidate_skill_ref={k: verified_candidate[k] for k in skill},
            s8b_receipt_id=verified_candidate["receipt_id"],
        ),
    )
    runs = eval_client.get(f"{API}/batches/measured").json()["runs"]
    assert {r["arm"]: r["duration_sec"] for r in runs if r["sample_id"] == "migrated"} == {
        "baseline": 60 * old_minutes,
        "candidate": 60 * new_minutes,
    }
    total_minutes = old_minutes + new_minutes + 2 * 20 * ordinary_repeats
    assert sum(r["duration_sec"] for r in runs) == total_minutes * 60
    for result in (manifest, preview):
        assert result["paired_runs"] == 1 + ordinary_repeats
        assert result["total_executions"] == len(runs)
        assert result["estimated_container_hours"] == pytest.approx(total_minutes / 60)
        assert result["p95_estimation_basis"] == "heuristic_from_avg"
        assert result["estimated_p95_minutes"] == math.ceil(
            1.2 * max(old_minutes, new_minutes, 20, total_minutes / result["available_concurrency"])
        )
