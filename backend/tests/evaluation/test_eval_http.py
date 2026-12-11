"""Drive the ticket 08 contracts through the exported FastAPI entry point."""

from bwd.apps.api.main import create_app
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.settings import ROOT, Settings

API = "/api/v1/eval"


def test_eval_routes_are_exported_and_mock_control_is_local():
    paths = create_app().openapi()["paths"]
    for path in (
        "samples",
        "samples/query",
        "samples/heatmap",
        "samples/{sample_id}",
        "samples/{sample_id}/verify-repro",
        "datasets/freeze",
        "runs",
        "runs/{run_uuid}",
        "batches",
        "batches/{batch_run_id}",
    ):
        assert f"{API}/{path}" in paths
    controls = "/api/v1/dev/mock-faults"
    assert {"get", "post"} <= paths[controls].keys()
    assert controls not in create_app(Settings(adapter_mode="enterprise")).openapi()["paths"]


def test_eval_service_http_contract(verified_candidate, demo_targets, eval_client):
    engine, store, bucket = demo_targets
    from sqlalchemy.orm import Session
    from workbench_fixtures import task

    with Session(engine) as db, db.begin():
        task(db, "task")
    from io import BytesIO

    log = b"$ mvn verify\nrelease version 17 not supported\nexit=1\n"
    store.put_object(bucket, "input", BytesIO(log), len(log))
    client = eval_client
    template = {
        "lineage_id": "lin_foo",
        "product_id": "alpha",
        "language": "java",
        "build_tool": "maven",
        "eval_category_code": "build/toolchain",
        "difficulty": "easy",
        "entry_scenario": "mr_pipeline",
        "skill_runtime_context": "inline_ci_job",
        "expected_disposition": "must_fix",
        "expected_route": "standard_flow",
        "problem_input_uri": f"s3://{bucket}/input",
        "scoring_spec_json": {},
        "repro_env_meta": {
            "container_image_ref": "jdk11",
            "repro_build_cmd": "mvn verify",
            "expected_failure_fingerprint": "release version 17",
            "preexisting_dirty_files": [],
        },
    }

    def post(path, body):
        response = client.post(f"{API}/{path}", json=body)
        assert response.is_success, response.text
        return response.json()

    prod = dict(template, sample_id="prod", source_task_id="task")
    post("samples", prod)
    assert client.patch(f"{API}/samples/prod", json={"status": "active"}).status_code == 409
    assert post("samples/prod/verify-repro", {"sample_version": 1})["verified"]
    post(
        "samples",
        dict(template, sample_id="must", language="python", is_must_pass=True, status="active"),
    )
    post(
        "samples",
        dict(
            template,
            sample_id="slice",
            language="go",
            entry_scenario="local_compile",
            custom_tags=["cross_scenario"],
            status="active",
        ),
    )
    assert client.get(f"{API}/samples/heatmap").json()["total_samples"] == 3
    release = post("datasets/freeze", {"dataset_version": "ds-v1.0"})
    rules = [{"filters": {"language": "java"}, "repeats": 3}]
    query = {"rules": rules, "dataset_version": "ds-v1.0"}
    target = post("samples/query", query)
    assert (
        target["paired_runs"],
        target["total_executions"],
        target["estimated_container_hours"],
    ) == (
        3,
        6,
        2.5,
    )
    query["is_standard_release"] = True
    preview = post("samples/query", query)
    digest = compute_tree_digest(ROOT / "fixtures/mini_skill_repo", packaged=True)
    skill = {"enterprise_bundle_sha256": digest, "generic_skill_sha256": digest}
    body = dict(
        query,
        batch_run_id="http-batch",
        dataset_manifest_sha256=release["manifest_sha256"],
        optimization_goal="effectiveness",
        baseline_skill_ref=skill,
        candidate_skill_ref={k: verified_candidate[k] for k in skill},
        s8b_receipt_id=verified_candidate["receipt_id"],
        gate_rule_version="v1",
    )
    assert (
        client.post(f"{API}/batches", json=dict(body, dataset_manifest_sha256="0" * 64)).status_code
        == 409
    )
    manifest = post("batches", body)
    assert {s["sample_id"] for s in preview["deduped_samples"]} == {"prod", "must", "slice"}
    for field in (
        "paired_runs",
        "total_executions",
        "estimated_container_hours",
        "p95_estimation_basis",
    ):
        assert preview[field] == manifest[field]
    assert post("batches", body) == manifest
    runs = client.get(f"{API}/batches/http-batch").json()["runs"]
    assert len({r["run_uuid"] for r in runs}) == 10
    assert client.get(f"{API}/batches").json()[0]["batch_run_id"] == "http-batch"
    legacy = post("runs", {"eval_id": "prod"})
    assert legacy["idempotency_key"].startswith("legacy:prod:")
    status = client.get(f"{API}/runs/{legacy['run_uuid']}").json()
    assert status["batch_run_id"] is None
    assert (
        status["actual_sample_version"] == 1 and status["actual_enterprise_bundle_sha256"] == digest
    )
    assert status["host_receipt_version"] == "1.0" and status["duration_sec"] > 0
    assert status["token_usage"]["input_tokens"] > 0
    trigger = {
        "batch_run_id": "separate",
        "sample_id": "prod",
        "sample_version": 1,
        "arm": "candidate",
        "repeat_idx": 1,
        "idempotency_key": "single",
        "product_id": "alpha",
        "expected_enterprise_bundle_sha256": digest,
    }
    assert post("runs", trigger) == post("runs", trigger)
    assert client.post(f"{API}/runs", json=dict(trigger, model_id="another")).status_code == 409
    edited = client.patch(f"{API}/samples/prod", json={"scoring_spec_json": {"suite": "updated"}})
    assert (
        edited.json()["source_task_id"] == "task" and edited.json()["status"] == "draft_unverified"
    )
    assert post("samples/prod/verify-repro", {"sample_version": 2})["verified"]
    assert (
        client.patch(f"{API}/samples/prod", json={"status": "excluded"}).json()["status"]
        == "excluded"
    )
    assert {s["sample_id"] for s in client.get(f"{API}/samples?status=active").json()} == {
        "must",
        "slice",
    }
    assert {
        s["sample_id"]: s["sample_version"] for s in post("samples/query", query)["deduped_samples"]
    }["prod"] == 1
