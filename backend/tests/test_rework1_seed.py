import pytest
from fastapi.testclient import TestClient
from seed_fixtures import configure_seed_copy, run_seed
from sqlalchemy import text

from bwd.apps.api.main import create_app


@pytest.mark.parametrize(
    "key", ["demo-11-spec", "demo-11-profile", "demo-11-guide", "demo-11-candidate"]
)
def test_external(demo_targets, tmp_path, monkeypatch, key):
    engine, store, bucket = demo_targets
    monkeypatch.setenv("BWD_SEED_PROFILE", "multi")
    repos = configure_seed_copy(tmp_path, monkeypatch)
    with engine.begin() as db:
        db.execute(
            text("""INSERT INTO improvement_proposals
            (proposal_id,week_key,title,improvement_layer,risk_level,git_diff_text)
            VALUES (:id,'2026-W48','External','skill','low','external')"""),
            dict(id=key),
        )
        query = text("SELECT to_jsonb(t) FROM improvement_proposals t WHERE proposal_id=:id")
        before = db.scalar(query, dict(id=key))
    result = run_seed(repos, "--reset")
    with engine.connect() as db:
        assert db.scalar(query, dict(id=key)) == before
    assert result.returncode and "Demo seed collision: " + key in result.stderr
    assert not repos.exists() and not list(store.list_objects(bucket))


@pytest.mark.parametrize("check", ["audit", "migration"])
def test_seed(demo_targets, tmp_path, monkeypatch, check):
    engine, _, _ = demo_targets
    monkeypatch.setenv("BWD_SEED_PROFILE", "multi")
    repos = configure_seed_copy(tmp_path, monkeypatch)
    for args in [(), (), ("--reset",)]:
        result = run_seed(repos, *args)
        assert result.returncode == 0, result.stderr[-1000:]
        with TestClient(
            create_app(), headers={"x-bwd-user": "reviewer"}, raise_server_exceptions=False
        ) as http:
            if check == "audit":
                for path in ("", "/demo-11b-archived"):
                    assert http.get("/api/v1/audit/tasks" + path).status_code == 200
                with engine.begin() as db:
                    db.exec_driver_sql(
                        "UPDATE healing_tasks SET outer_final_status='unknown' "
                        "WHERE healing_task_id='demo-11b-archived'"
                    )
            else:
                b = http.get("/api/v1/eval/batches/demo-gate-11b").json()
                assert b["gate_status"] == "PASS"
                receipts = http.get(
                    "/api/v1/workbench/s8b/receipts", params={"skill_id": b["skill_id"]}
                ).json()
                receipt = next(r for r in receipts if r["receipt_id"] == b["s8b_receipt_id"])

                def pair(row):
                    return (
                        row["sample_id"],
                        row["baseline_sample_version"],
                        row["candidate_sample_version"],
                    )

                assert (
                    [pair(m) for m in receipt["policy_migrations"] if m["confirmed"]]
                    == [pair(row) for row in b["frozen_samples"] if row["is_policy_migrated"]]
                    == [("demo-tier-alpha-project", 1, 2)]
                )
                assert {
                    r["arm"]: r["duration_sec"]
                    for r in b["runs"]
                    if r["sample_id"] == "demo-tier-alpha-project"
                } == {"baseline": 1200, "candidate": 480}


@pytest.mark.parametrize("key", ["demo-gate-policy-v1", "ds-v1.0"])
def test_external_legacy_dataset(demo_targets, tmp_path, monkeypatch, key):
    engine, store, bucket = demo_targets
    monkeypatch.setenv("BWD_SEED_PROFILE", "multi")
    repos = configure_seed_copy(tmp_path, monkeypatch)
    with engine.begin() as db:
        db.execute(
            text("""INSERT INTO legacy_eval.eval_dataset_releases
            (dataset_version,sample_manifest,manifest_sha256,notes)
            VALUES (:id,'[]',repeat('a',64),'external')"""),
            dict(id=key),
        )
    result = run_seed(repos, "--reset")
    assert result.returncode and "Demo seed collision: " + key in result.stderr
    assert not repos.exists() and not list(store.list_objects(bucket))
