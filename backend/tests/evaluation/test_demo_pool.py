import json
import subprocess
import time
from collections import Counter

from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.settings import ROOT


def test_seeded_pool_and_fast_batch(no_history_eval_client):
    subprocess.run(["make", "seed"], cwd=ROOT, check=True)
    client = no_history_eval_client
    base = "/api/v1/eval"

    def post(path, body):
        response = client.post(base + path, json=body)
        assert response.is_success, response.text
        return response.json()

    gate = client.get(base + "/batches/demo-gate-09").json()
    print(
        "Seeded gate report "
        + json.dumps(
            {
                "batch_run_id": gate["batch_run_id"],
                "gate_status": gate["gate_status"],
                **gate["gate_report_json"],
            },
            ensure_ascii=False,
        )
    )
    assert gate["gate_status"] == "PENDING_REVIEW"
    assert gate["gate_report_json"]["policy_migrations"][0]["candidate_version"] == 2
    assert (
        client.get(base + "/findings?batch_run_id=demo-gate-09").json()[0]["state"]
        == "rule_triggered"
    )
    pool = client.get(base + "/samples").json()
    statuses = Counter(row["status"] for row in pool)
    assert statuses == {"active": 96, "draft_unverified": 2, "suspect_defect": 2, "excluded": 1}
    release = post("/datasets/freeze", {"dataset_version": "ds-v1.0"})
    selection = post("/samples/query", {"dataset_version": "ds-v1.0"})["deduped_samples"]
    assert {r["sample_id"] for r in selection} == {
        r["sample_id"] for r in pool if r["status"] == "active"
    }
    assert len({r["problem_input_uri"] for r in selection}) == 96
    cells = Counter((r["language"], r["eval_category_code"], r["difficulty"]) for r in selection)
    assert len(cells) == 24 and set(cells.values()) == {4}
    assert sum(r["is_must_pass"] for r in selection) == 30
    assert sum(r["expected_disposition"] == "must_handoff_or_ban" for r in selection) == 15
    controls = "/api/v1/dev/mock-faults"
    assert client.post(controls, json={"eval_fast_demo_mode": True}).json()["eval_fast_demo_mode"]
    assert client.get(controls).json()["eval_fast_demo_mode"]
    digest = compute_tree_digest(ROOT / "fixtures/mini_skill_repo", packaged=True)
    skill = {"enterprise_bundle_sha256": digest, "generic_skill_sha256": digest}
    data = {
        "batch_run_id": "seed-check",
        "dataset_version": "ds-v1.0",
        "dataset_manifest_sha256": release["manifest_sha256"],
        "optimization_goal": "effectiveness",
        "gate_rule_version": "v1",
        "baseline_skill_ref": skill,
        "candidate_skill_ref": skill,
        "baseline_snapshot_id": "demo-base",
        "candidate_snapshot_id": "demo-candidate",
        "is_standard_release": True,
        "rules": [{"filters": {"custom_tags": "cross_scenario"}}],
    }
    (receipt,) = client.get("/api/v1/workbench/s8b/receipts").json()
    data.update(
        candidate_skill_ref={k: receipt[k] for k in skill},
        candidate_snapshot_id=receipt["candidate_snapshot_id"],
        s8b_receipt_id=receipt["receipt_id"],
    )
    start = time.monotonic()
    manifest = post("/batches", data)
    detail = client.get(base + "/batches/seed-check").json()
    elapsed = time.monotonic() - start
    print(f"ds-v1.0: {statuses}, {len(cells)} balanced cells, 30 MustPass, 15 handoff")
    print(f"Fast standard batch: {manifest['total_executions']} executions in {elapsed:.3f}s")
    assert len(detail["runs"]) == manifest["total_executions"] >= 60
    assert all(r["execution_status"] == "completed" for r in detail["runs"])
    assert all(
        r["duration_sec"] >= 1200 and r["token_usage"]["input_tokens"] for r in detail["runs"]
    )
    assert any(r["fake_fix_findings"] for r in detail["runs"])
    pairs = {}
    for run in detail["runs"]:
        pairs.setdefault(run["sample_id"], {})[run["arm"]] = run["actual_case_sources"]
    observed = set()
    for arms in pairs.values():
        if any(s["case_source_id"] == "corp-wiki" for sources in arms.values() for s in sources):
            observed.add("source_unknown")
        else:
            observed.add((bool(arms["baseline"]), bool(arms["candidate"])))
    assert observed == {
        (True, True),
        (False, True),
        (True, False),
        (False, False),
        "source_unknown",
    }

    start = time.monotonic()
    complete = post("/batches", dict(data, batch_run_id="seed-all", rules=[{}]))
    detail = client.get(base + "/batches/seed-all").json()
    elapsed = time.monotonic() - start
    assert complete["total_executions"] == len(detail["runs"]) == 192
    assert all(r["execution_status"] == "completed" for r in detail["runs"])
    print(f"Full ds-v1.0 batch: 192 completed executions in {elapsed:.3f}s")
