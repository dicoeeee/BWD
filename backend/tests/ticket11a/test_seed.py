import subprocess

from seed_fixtures import assert_full_demo
from skill_fixtures import EVAL, exchange
from sqlalchemy import text

from bwd.kernel.settings import ROOT


def test_clean_seed_and_http_cannot_restore_legacy_as_new_batch(
    demo_targets, tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from bwd.apps.api.main import create_app

    engine, _, _ = demo_targets
    monkeypatch.setenv("BWD_DEMO_GIT_DIR", str(tmp_path / "git"))
    subprocess.run(["make", "seed"], cwd=ROOT, check=True)
    with engine.connect() as db:
        assert_full_demo(db)
        counts = {
            t: db.exec_driver_sql(f"SELECT count(*) FROM {t}").scalar_one()
            for t in (
                "healing_tasks",
                "healing_rounds",
                "mr_backfill_events",
                "attribution_cards",
                "problem_patterns",
            )
        }
        print(
            "Clean seed:",
            counts,
            "active KB members:",
            db.exec_driver_sql(
                "SELECT count(*) FROM kb_snapshot_blobs WHERE snapshot_id=(SELECT snapshot_id "
                "FROM kb_snapshots WHERE is_active_release)"
            ).scalar_one(),
        )
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as client:
        manifest = client.get(EVAL + "/batches/demo-gate-09").json()
        assert (
            manifest["gate_status"] == "PENDING_REVIEW"
            and manifest["selection_policy_json"] is None
        )
        body = {
            k: manifest[k]
            for k in (
                "dataset_version",
                "dataset_manifest_sha256",
                "baseline_skill_ref",
                "candidate_skill_ref",
                "s8b_receipt_id",
                "optimization_goal",
                "gate_rule_version",
            )
        }
        assert (
            body["dataset_version"] == "demo-gate-policy-v1" and body["gate_rule_version"] == "v1"
        )
        body["batch_run_id"] = "external-seed-replay"
        response = client.post(EVAL + "/batches", json=body)
        with engine.connect() as db:
            trials = db.scalar(
                text("SELECT count(*) FROM legacy_eval.eval_runs WHERE batch_run_id=:id"),
                {"id": body["batch_run_id"]},
            )
        assert (
            response.status_code == 409 and "missing" in response.json()["message"] and trials == 0
        )
        print(
            "demo-gate-09:",
            manifest["gate_status"],
            "normal HTTP:",
            exchange(response),
            "SQL trials:",
            trials,
        )
