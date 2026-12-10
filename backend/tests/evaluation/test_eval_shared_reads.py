from eval_fixtures import sample
from s8_fixtures import bind

from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.settings import ROOT


def test_evaluation_reads_are_shared_and_governance_writes_require_reviewer(
    verified_candidate, eval_client
):
    api = "/api/v1/eval"
    payload = sample("beta-case", product_id="beta", status="active").model_dump(mode="json")
    assert eval_client.post(f"{api}/samples", json=payload).is_success
    alpha = {"x-bwd-user": "alpha"}
    listed = eval_client.get(f"{api}/samples", headers=alpha)
    assert [(row["sample_id"], row["product_id"]) for row in listed.json()] == [
        ("beta-case", "beta")
    ]
    preview = eval_client.post(f"{api}/samples/query", json={}, headers=alpha)
    assert [row["sample_id"] for row in preview.json()["deduped_samples"]] == ["beta-case"]
    assert eval_client.get(f"{api}/samples/heatmap", headers=alpha).json()["total_samples"] == 1
    release = eval_client.post(f"{api}/datasets/freeze", json={"dataset_version": "shared"}).json()
    digest = compute_tree_digest(ROOT / "fixtures/mini_skill_repo", packaged=True)
    skill = {"generic_skill_sha256": digest, "enterprise_bundle_sha256": digest}
    batch = {
        "batch_run_id": "shared",
        "dataset_version": "shared",
        "dataset_manifest_sha256": release["manifest_sha256"],
        "gate_rule_version": "v1",
        "optimization_goal": "efficiency",
        "baseline_skill_ref": skill,
        "candidate_skill_ref": skill,
    }
    assert eval_client.post(f"{api}/batches", json=bind(batch, verified_candidate)).is_success
    assert eval_client.get(f"{api}/batches", headers=alpha).json()[0]["batch_run_id"] == "shared"
    runs = eval_client.get(f"{api}/batches/shared", headers=alpha).json()["runs"]
    run_uuid = runs[0]["run_uuid"]
    assert (
        eval_client.get(f"{api}/runs/{run_uuid}", headers=alpha).json()["sample_id"] == "beta-case"
    )
    for method, path, body in [
        ("post", "samples", payload),
        ("patch", "samples/beta-case", {"status": "excluded"}),
        ("post", "samples/beta-case/verify-repro", {"sample_version": 1}),
        ("post", "datasets/freeze", {"dataset_version": "unauthorized"}),
        ("post", f"runs/{run_uuid}/cancel", None),
    ]:
        result = eval_client.request(method, f"{api}/{path}", json=body, headers=alpha)
        assert result.status_code == 403
