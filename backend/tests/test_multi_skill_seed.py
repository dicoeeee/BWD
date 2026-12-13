"""The default demo uses the same receipt, dispatch and Gate path as a standard batch."""

import subprocess

import pytest
from fastapi.testclient import TestClient
from seed_fixtures import configure_seed_copy, run_seed
from sqlalchemy import text

from bwd.apps.api.main import create_app
from bwd.apps.bootstrap import build_evaluation
from bwd.domains.workbench.facade import ANALYSIS_WEEK_JOB
from bwd.kernel.settings import ROOT, Settings
from bwd.ports.eval_service import EvalSampleUpsertRequest, SampleWriteScope


def test_default_seed_dispatches_tiered_standard_batch(demo_targets, tmp_path, monkeypatch):
    engine, _, _ = demo_targets
    monkeypatch.delenv("BWD_SEED_PROFILE", raising=False)
    # Keep the rich history checks in the legacy suite.
    repos = configure_seed_copy(tmp_path, monkeypatch)
    subprocess.run(["make", "seed"], cwd=ROOT, check=True)
    with engine.connect() as db:
        skills = dict(db.execute(text("SELECT skill_id, status FROM skills")).all())
        assert skills == {
            "ci-self-healing": "active",
            "ci-self-healing-local": "active",
            "alpha-core-version": "active",
            "ci-self-healing-legacy": "archived",
        }
        batch = (
            db.execute(
                text("SELECT * FROM eval_batch_manifests WHERE batch_run_id='demo-gate-11b'")
            )
            .mappings()
            .one()
        )
        assert batch["dataset_version"] == "ds-v2.0"
        assert batch["gate_status"] == "PASS" and batch["is_standard_release"]
        assert batch["selection_policy_json"]["policy_version"] == "v2"
        assert batch["selection_policy_json"]["required_generic_p0_refs"]
        assert batch["selection_policy_json"]["required_scoped_p0_refs"]
        assert (
            db.scalar(
                text(
                    "SELECT gate_status FROM eval_batch_manifests WHERE batch_run_id='demo-gate-09'"
                )
            )
            == "PENDING_REVIEW"
        )
        receipt = (
            db.execute(
                text("SELECT * FROM s8_check_receipts WHERE receipt_id=:receipt"),
                {"receipt": batch["s8b_receipt_id"]},
            )
            .mappings()
            .one()
        )
        assert receipt["blocking_error"] is None and receipt["stage"] == "s8b"
        summary = receipt["check_summary_json"]
        assert summary["passed"] and summary["package_root"] == "bundle"
        assert all(summary[key] for key in ("candidate_repo", "candidate_commit", "candidate_tag"))
        baseline = batch["baseline_skill_ref"]
        pin = baseline["skill_download_config"]
        base_skill = subprocess.check_output(
            [
                "git",
                "--git-dir",
                repos / f"{pin['candidate_repo']}.git",
                "show",
                f"{pin['candidate_tag']}:{pin['package_root']}/SKILL.md",
            ],
            text=True,
        )
        assert (
            base_skill
            == (
                ROOT / "fixtures/multi_skill_repo/skills/ci-self-healing-local/SKILL.md"
            ).read_text()
        )
        assert (
            baseline["generic_skill_sha256"]
            == receipt["verified_baseline_json"]["generic_skill_sha256"]
        )
        assert baseline["enterprise_bundle_sha256"] != receipt["enterprise_bundle_sha256"]
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as client:
        response = client.get("/api/v1/eval/batches/demo-gate-11b")
        assert response.is_success, response.text
        detail = response.json()
        assert detail["gate_status"] == "PASS"
        assert {
            run["actual_enterprise_bundle_sha256"]
            for run in detail["runs"]
            if run["arm"] == "baseline" and run["is_effective_attempt"]
        } == {baseline["enterprise_bundle_sha256"]}
        entries = {sample["sample_id"]: sample for sample in detail["frozen_samples"]}
        passing = {
            entries[run["sample_id"]]["entry_scenario"]
            for run in detail["runs"]
            if run["arm"] == "candidate"
            and run["is_effective_attempt"]
            and run["eval_verdict"] == "pass"
            and run["actual_sample_version"]
            == entries[run["sample_id"]]["candidate_sample_version"]
            and run["actual_enterprise_bundle_sha256"] == receipt["enterprise_bundle_sha256"]
        }
        assert passing == {"local_compile", "local_log_download"}

        for entry, skill in (
            ("mr_pipeline", "ci-self-healing"),
            ("local_compile", "ci-self-healing-local"),
            ("local_log_download", "ci-self-healing-local"),
        ):
            binding = client.get("/api/v1/skills/resolve", params={"entry_scenario": entry})
            assert binding.json()["skill_id"] == skill and binding.json()["scope_level"] == "global"
        for coordinates, scope in (
            ({"product_id": "beta"}, "global"),
            ({"product_id": "alpha"}, "product"),
            ({"product_id": "alpha", "project_id": "core"}, "project"),
            ({"product_id": "alpha", "project_id": "core", "repo_id": "alpha-core"}, "repo"),
        ):
            binding = client.get(
                "/api/v1/skills/resolve",
                params={"entry_scenario": "version_pipeline", **coordinates},
            ).json()
            assert binding["scope_level"] == scope
            expected_skill = "alpha-core-version" if scope == "repo" else "ci-self-healing"
            assert binding["skill_id"] == expected_skill
        hidden = client.get("/api/v1/skills/alpha-core-version", headers={"x-bwd-user": "beta"})
        assert hidden.status_code == 404
        archived = client.get(
            "/api/v1/workbench/overview/weekly", params={"skill_id": "ci-self-healing-legacy"}
        )
        assert archived.is_success and archived.json()["available_weeks"]


@pytest.mark.parametrize(
    ("table", "key", "value", "populate"),
    [
        (
            "skills",
            "skill_id",
            "ci-self-healing-local",
            """
            INSERT INTO skills (skill_id, display_name, platform_a_name, git_repo_id, skill_dir,
                                supported_entry_scenarios)
            VALUES ('ci-self-healing-local','External','external','mini_skill_repo',
                    'skills/ci-self-healing',ARRAY['mr_pipeline'])""",
        ),
        (
            "skill_bindings",
            "binding_id",
            "demo-11b-version-repo",
            """
            INSERT INTO skill_bindings (binding_id,skill_id,entry_scenario,scope_level,status)
            VALUES ('demo-11b-version-repo','ci-self-healing','mr_pipeline','global','inactive')
            """,
        ),
        (
            "healing_tasks",
            "healing_task_id",
            "demo-11b-archived",
            """
            INSERT INTO healing_tasks (healing_task_id, product_id, project_id, lineage_id,
                entry_scenario, log_source, skill_runtime_context, skill_version, case_source_type,
                outer_final_status, diff_extract_status, task_started_at)
            VALUES ('demo-11b-archived','alpha','core','external','mr_pipeline','ci_job',
                'inline_ci_job','external','unqueried','unknown','not_applicable_skip',now())""",
        ),
        (
            "improvement_proposals",
            "proposal_id",
            "demo-11b-local-handoff",
            """
            INSERT INTO improvement_proposals (proposal_id, week_key, title, improvement_layer,
                                               risk_level, git_diff_text)
            VALUES ('demo-11b-local-handoff','2026-W48','External','skill','low','external')""",
        ),
        (
            "legacy_eval.eval_dataset_releases",
            "dataset_version",
            "ds-v2.0",
            """
            INSERT INTO legacy_eval.eval_dataset_releases
                (dataset_version,sample_manifest,manifest_sha256,notes)
            VALUES ('ds-v2.0','[]',repeat('a',64),'external')""",
        ),
        (
            "eval_batch_manifests",
            "batch_run_id",
            "demo-gate-11b",
            """
            INSERT INTO eval_batch_manifests (
                batch_run_id,dataset_version,dataset_manifest_sha256,optimization_goal,
                baseline_skill_ref,candidate_skill_ref,gate_rule_version,tag_query_rules,
                frozen_samples,paired_runs,total_executions,estimated_container_hours,
                available_concurrency,estimated_p95_minutes
            ) VALUES ('demo-gate-11b','external',repeat('a',64),'efficiency',
                      '{}','{}','v2','[]','[]',0,0,0,1,0)""",
        ),
    ],
)
def test_reset_preflights_unowned_demo_ids(
    demo_targets, tmp_path, monkeypatch, table, key, value, populate
):
    engine, storage, bucket = demo_targets
    monkeypatch.setenv("BWD_SEED_PROFILE", "multi")
    repos = configure_seed_copy(tmp_path, monkeypatch)
    with engine.begin() as db:
        db.exec_driver_sql(populate)
        snapshot = text(f"SELECT to_jsonb(t) FROM {table} t WHERE {key}=:id")
        before = db.scalar(snapshot, {"id": value})
    result = run_seed(repos, "--reset")
    with engine.connect() as db:
        assert db.scalar(snapshot, {"id": value}) == before
    assert result.returncode != 0
    assert f"Demo seed collision: {value}" in result.stderr
    assert not repos.exists()
    assert list(storage.list_objects(bucket)) == []


def test_reset_refuses_unowned_tiered_sample(demo_targets, tmp_path, monkeypatch):
    engine, storage, bucket = demo_targets
    monkeypatch.setenv("BWD_SEED_PROFILE", "multi")
    repos = configure_seed_copy(tmp_path, monkeypatch)
    service = build_evaluation(Settings(), engine=engine).service
    sample_id = "demo-tier-alpha-project"
    service.upsert_sample(
        EvalSampleUpsertRequest(
            sample_id=sample_id,
            lineage_id="external",
            product_id="beta",
            language="java",
            build_tool="maven",
            eval_category_code="build/toolchain",
            difficulty="easy",
            entry_scenario="local_compile",
            skill_runtime_context="local_checkout",
            expected_disposition="must_handoff_or_ban",
            expected_route="diagnose_then_handoff",
            problem_input_uri="s3://inputs/java",
            scoring_spec_json={"build_command": "mvn verify"},
        ),
        actor=SampleWriteScope(is_bwd_reviewer=True),
    )
    before = service.get_sample_version(sample_id, 1)
    objects = {obj.object_name for obj in storage.list_objects(bucket, recursive=True)}
    result = run_seed(repos, "--reset")
    assert result.returncode != 0
    assert f"Demo seed collision: {sample_id}" in result.stderr
    assert service.get_sample_version(sample_id, 1) == before
    assert not repos.exists()
    assert {obj.object_name for obj in storage.list_objects(bucket, recursive=True)} == objects


def test_reset_restores_default_analysis_with_archived_and_other_skill_tasks(
    demo_targets, tmp_path, monkeypatch
):
    engine, _, _ = demo_targets
    monkeypatch.setenv("BWD_SEED_PROFILE", "multi")
    repos = configure_seed_copy(tmp_path, monkeypatch, weekly_volume=[13, 13, 13, 13, 13])
    run_seed(repos).check_returncode()
    counts = "SELECT pattern_id, occurrences_4w FROM problem_patterns ORDER BY pattern_id"
    local_job = f"{ANALYSIS_WEEK_JOB}:ci-self-healing-local"
    with engine.begin() as db:
        original = db.exec_driver_sql(counts).all()
        assert any(count for _, count in original)
        db.execute(
            text(
                "INSERT INTO sync_cursors (job_name,cursor) VALUES (:job,'2040-W01'),"
                "(:local,'2030-W01')"
            ),
            {"job": ANALYSIS_WEEK_JOB, "local": local_job},
        )
        db.exec_driver_sql("UPDATE problem_patterns SET occurrences_4w=999")
        db.exec_driver_sql("""
            INSERT INTO healing_tasks (healing_task_id, product_id, project_id, lineage_id,
                entry_scenario, log_source, skill_runtime_context, skill_version, case_source_type,
                outer_final_status, diff_extract_status, task_started_at, skill_id)
            SELECT 'external-local',product_id,project_id,'external-local',entry_scenario,
                log_source,skill_runtime_context,skill_version,case_source_type,outer_final_status,
                diff_extract_status,task_started_at,'ci-self-healing-local'
            FROM healing_tasks WHERE healing_task_id='demo-11b-archived'
        """)
    run_seed(repos, "--reset").check_returncode()
    with engine.connect() as db:
        cursors = dict(
            db.execute(
                text("SELECT job_name,cursor FROM sync_cursors WHERE job_name IN (:job,:local)"),
                {"job": ANALYSIS_WEEK_JOB, "local": local_job},
            ).all()
        )
        assert cursors == {local_job: "2030-W01"}
        assert db.exec_driver_sql(counts).all() == original
        assert (
            db.exec_driver_sql(
                "SELECT skill_id FROM healing_tasks WHERE healing_task_id='external-local'"
            ).scalar_one()
            == "ci-self-healing-local"
        )
