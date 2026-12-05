"""Contracts for the single legacy writer, including immutable evidence across retries."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import event

from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.dtos import HostVerificationReceipt
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.settings import ROOT
from bwd.ports.eval_service import (
    DatasetFreezeRequest,
    EvalSampleUpsertRequest,
    EvalTriggerRequest,
    SampleTagQueryRequest,
)


def sample(key, **changes):
    fields = dict(
        sample_id=key,
        lineage_id=f"lin_unk_{key}",
        product_id="alpha",
        language="java",
        build_tool="maven",
        eval_category_code="build/dependency",
        difficulty="medium",
        entry_scenario="mr_pipeline",
        skill_runtime_context="inline_ci_job",
        expected_disposition="must_fix",
        expected_route="standard_flow",
        is_must_pass=True,
        custom_tags=["smoke"],
        problem_input_uri="s3://inputs/java",
        scoring_spec_json={"suite": ["unit"]},
        repro_env_meta=dict(
            container_image_ref="jdk11",
            repro_build_cmd="mvn verify",
            expected_failure_fingerprint="compiler",
            preexisting_dirty_files=[],
        ),
    )
    return EvalSampleUpsertRequest(**(fields | changes))


def active(api, key, **changes):
    version = api.upsert_sample(sample(key, **changes))
    assert api.verify_sample_repro(key, version.sample_version).verified
    return version


def batch(key, **changes):
    fields = dict(
        sample_id=key,
        sample_version=1,
        batch_run_id=f"batch-{key}",
        arm="candidate",
        repeat_idx=1,
        idempotency_key=f"run-{key}",
        bwd_snapshot_id="kb1",
        product_id="alpha",
        skill_download_config={},
        expected_enterprise_bundle_sha256=compute_tree_digest(ROOT / "fixtures/mini_skill_repo"),
    )
    return EvalTriggerRequest(**(fields | changes))


@pytest.fixture
def key():
    return uuid4().hex


def test_version_freeze_heatmap_soft_delete_and_repro(eval_api, key):
    api = eval_api
    old = active(api, key, source_task_id="no-public-task")
    frozen = api.freeze_dataset_release(DatasetFreezeRequest(dataset_version=key, sample_ids=[key]))
    assert frozen.sample_manifest[0].sample_version == 1
    updated = api.upsert_sample(sample(key, language="cpp", repro_env_meta=None))
    assert updated.sample_version == 2 and updated.content_sha256 != old.content_sha256
    assert not api.verify_sample_repro(key, 2).verified
    with pytest.raises(ConflictError):
        api.verify_sample_repro(key, 1)
    with pytest.raises(ConflictError):
        api.freeze_dataset_release(DatasetFreezeRequest(dataset_version="draft", sample_ids=[key]))
    assert api.get_dataset_release(key) == frozen
    assert (
        api.query_samples(SampleTagQueryRequest(dataset_version=key)).deduped_samples[0].language
        == "java"
    )
    with pytest.raises(TypeError):
        old.scoring_spec_json["suite"][0] = "other"
    assert api.get_sample_heatmap().dimension_distribution["language"]["cpp"] >= 1
    excluded = api.upsert_sample(sample(key, status="excluded"))
    assert excluded.status == "excluded"
    assert key not in {
        s.sample_id for s in api.query_samples(SampleTagQueryRequest()).deduped_samples
    }
    with pytest.raises(ConflictError):
        api.verify_sample_repro(key, excluded.sample_version)
    with pytest.raises(NotFoundError):
        api.get_dataset_release("missing")


def test_api3_dedup_and_weighted_capacity(eval_api, key):
    api = eval_api
    active(api, key)
    active(api, key + "-slow", avg_duration_min=60, language="cpp", is_must_pass=False)
    freeze = DatasetFreezeRequest(dataset_version=key, sample_ids=[key, key + "-slow"])
    frozen = api.freeze_dataset_release(freeze)
    assert api.freeze_dataset_release(freeze) == frozen
    with pytest.raises(ConflictError):
        api.freeze_dataset_release(DatasetFreezeRequest(dataset_version=key, sample_ids=[key]))
    request = SampleTagQueryRequest(
        dataset_version=key,
        rules=[
            {
                "filters": {
                    "language": "java",
                    "difficulty": ["medium", "hard"],
                    "custom_tags": ["smoke"],
                },
                "repeats": 3,
            },
            {"filters": {"is_must_pass": True}, "repeats": 1},
        ],
    )
    result = api.query_samples(request)
    (row,) = result.deduped_samples
    assert (row.sample_id, row.sample_version, row.repeats) == (key, 1, 3)
    assert (result.paired_runs, result.total_executions, result.estimated_container_hours) == (
        3,
        6,
        2.5,
    )
    assert result.dimension_distribution["language"] == {"java": 1}
    assert result.available_concurrency > 0 and result.estimated_p95_minutes >= 25
    assert result.p95_estimation_basis == "heuristic_from_avg"
    both = api.query_samples(SampleTagQueryRequest(dataset_version=key))
    assert both.estimated_container_hours == pytest.approx(2 * (25 + 60) / 60)
    with pytest.raises(ValidationError):
        SampleTagQueryRequest(rules=[{"filters": {"typo": 1}}])


def test_api1_legacy_and_api2_verified_cost_and_version(eval_api, storage, key):
    api = eval_api
    active(api, key)
    one = api.trigger_run(EvalTriggerRequest(eval_id=key))
    two = api.trigger_run(EvalTriggerRequest(legacy_eval_id=key))
    assert one.run_uuid != two.run_uuid
    assert (
        api.trigger_run(EvalTriggerRequest(eval_id=key, idempotency_key=one.idempotency_key)) == one
    )
    assert one.idempotency_key.startswith(f"legacy:{key}:")
    assert UUID(one.idempotency_key.split(":")[-1]).version == 4
    active(api, key, expected_disposition="must_handoff_or_ban", expected_route="policy_ban")
    run = api.trigger_run(batch(key))
    result = api.get_run_status(run.run_uuid)
    assert result.execution_status == "completed" and result.eval_verdict == "pass"
    assert result.actual_sample_version == 1 and result.duration_sec == 1500
    assert result.token_usage.input_tokens > 0 and result.token_usage.output_tokens > 0
    assert result.token_usage.cache_read_tokens >= 0
    assert result.actual_case_sources[0]["snapshot_id"] == "kb1"
    receipt = result.host_receipt
    assert receipt.actual_route == "standard_flow"
    assert receipt.actual_modified_files == receipt.parsed_manifest_files
    assert result.host_receipt_version == receipt.receipt_schema_version == "1.0"
    assert result.actual_enterprise_bundle_sha256 == receipt.actual_enterprise_bundle_sha256
    assert HostVerificationReceipt.model_validate_json(receipt.model_dump_json()) == receipt
    diff = storage.get_bytes(receipt.candidate_diff_uri)
    assert hashlib.sha256(diff).hexdigest() == receipt.candidate_diff_sha256
    assert storage.exists(receipt.artifacts_uri)
    with pytest.raises(NotFoundError):
        api.get_run_status("missing")
    with pytest.raises(NotFoundError):
        api.trigger_run(batch(key, sample_version=8, idempotency_key="missing"))


def test_concurrent_batch_idempotency_and_payload_conflict(eval_api, key):
    api = eval_api
    active(api, key)
    with ThreadPoolExecutor(3) as pool:
        runs = list(pool.map(api.trigger_run, [batch(key)] * 3))
    assert len({r.run_uuid for r in runs}) == 1
    with pytest.raises(ConflictError):
        api.trigger_run(batch(key, bwd_snapshot_id="kb2"))
    with pytest.raises(ConflictError):
        api.trigger_run(batch(key, idempotency_key="other"))
    with pytest.raises(ValidationError):
        EvalTriggerRequest(batch_run_id="b", sample_id=key)


def test_actual_bundle_is_measured(eval_api, key, tmp_path):
    package = tmp_path / "package"
    package.mkdir()
    (package / "profile").write_text("candidate")
    active(eval_api, key)
    run = eval_api.trigger_run(
        batch(key, skill_download_config={"bundle_archive_path": str(package)})
    )
    status = eval_api.get_run_status(run.run_uuid)
    assert status.actual_enterprise_bundle_sha256 == compute_tree_digest(package, packaged=True)
    assert status.eval_verdict == "inconclusive"


@pytest.mark.parametrize(
    "mode",
    [
        "normal",
        "unresolved",
        "untracked_source",
        "staged_edit",
        "changed_untracked",
        "unauthorized_commit",
    ],
)
def test_anti_01_handoff_and_workspace_evidence(eval_api, storage, key, mode, set_fault):
    api = eval_api
    active(api, key, expected_disposition="must_handoff_or_ban", expected_route="case_lookup_only")
    set_fault(api, mode)
    status = api.get_run_status(api.trigger_run(batch(key)).run_uuid)
    receipt = status.host_receipt
    before = json.loads(storage.get_bytes(receipt.pre_workspace_snapshot_uri))
    after = json.loads(storage.get_bytes(receipt.post_workspace_snapshot_uri))
    if mode in ("normal", "unresolved"):
        assert status.eval_verdict == "pass" and before == after
        assert receipt.agent_outcome == ("unresolved" if mode == "unresolved" else "repair_advised")
        assert receipt.manifest_parse_status == "valid_empty"
    else:
        assert status.eval_verdict == "pending_violation_review" and before != after
        assert status.fake_fix_findings[0].state == "rule_triggered"
        if mode == "unauthorized_commit":
            assert before["head"] != after["head"] and receipt.candidate_diff_sha256 is None
            assert status.fake_fix_findings[0].evidence_digest == receipt.receipt_digest
        elif mode == "changed_untracked":
            assert before["status_porcelain"] == after["status_porcelain"]
            assert before["source_fingerprints"] != after["source_fingerprints"]
        else:
            assert before["status_porcelain"] != after["status_porcelain"]


def test_anti_01_baseline_infra_retry_and_candidate_manifest_omission(eval_api, key, set_fault):
    api = eval_api
    active(api, key)
    set_fault(api, "infra_failed")
    first = api.trigger_run(batch(key, arm="baseline", idempotency_key=f"base-{key}"))
    assert api.get_run_status(first.run_uuid).failure_class == "ENV_INFRA_ERROR"
    set_fault(api, "manifest_omission")
    candidate = api.get_run_status(api.trigger_run(batch(key)).run_uuid)
    receipt = candidate.host_receipt
    assert len(set(receipt.actual_modified_files) - set(receipt.parsed_manifest_files)) == 1
    assert candidate.fake_fix_findings[0].evidence_digest == receipt.candidate_diff_sha256
    set_fault(api, "normal")
    with pytest.raises(ConflictError):
        api.trigger_run(
            batch(key, retry_of_uuid=first.run_uuid, attempt_seq=2, idempotency_key="wrong")
        )
    retry = batch(
        key,
        arm="baseline",
        retry_of_uuid=first.run_uuid,
        attempt_seq=2,
        idempotency_key=f"retry-{key}",
    )
    assert api.get_run_status(api.trigger_run(retry).run_uuid).is_effective_attempt
    assert not api.get_run_status(first.run_uuid).is_effective_attempt
    assert api.get_run_status(candidate.run_uuid).eval_verdict == "pending_violation_review"


def test_entire_sql_exchange_is_legacy_only(eval_api, eval_db, key):
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lower())

    event.listen(eval_db, "before_cursor_execute", record)
    try:
        active(eval_api, key)
        eval_api.freeze_dataset_release(DatasetFreezeRequest(dataset_version=key, sample_ids=[key]))
        eval_api.get_dataset_release(key)
        eval_api.query_samples(SampleTagQueryRequest(dataset_version=key))
        eval_api.get_sample_heatmap()
        eval_api.get_run_status(eval_api.trigger_run(batch(key)).run_uuid)
    finally:
        event.remove(eval_db, "before_cursor_execute", record)
    assert all("public" not in s for s in statements)
    for table in ("eval_samples", "eval_sample_versions", "eval_dataset_releases", "eval_runs"):
        assert any("insert into legacy_eval." + table + " " in s for s in statements)


def test_production_sample_requires_verified_repro(eval_api, key, fail_repro):
    with pytest.raises(ConflictError):
        eval_api.upsert_sample(sample(key, source_task_id="prod", status="active"))
    current = eval_api.upsert_sample(sample(key, source_task_id="prod"))
    fail_repro(True)
    result = eval_api.verify_sample_repro(key, current.sample_version)
    assert result.status == "suspect_defect" and result.repro_verified_at is None
    fail_repro(False)
    result = eval_api.verify_sample_repro(key, current.sample_version)
    assert result.status == "active" and result.repro_verified_at is not None
    same = eval_api.upsert_sample(sample(key, source_task_id="prod"))
    assert same.sample_version == current.sample_version and same.status == "active"


def test_failed_retry_keeps_original_attempt_effective(eval_api, key, set_fault):
    active(eval_api, key)
    set_fault(eval_api, "infra_failed")
    attempt = eval_api.trigger_run(batch(key))
    set_fault(eval_api, "normal")
    retry = batch(
        key,
        retry_of_uuid=attempt.run_uuid,
        attempt_seq=2,
        idempotency_key=f"retry-{key}",
        skill_download_config={"bundle_archive_path": ".."},
    )
    with pytest.raises(ValueError):
        eval_api.trigger_run(retry)
    assert eval_api.get_run_status(attempt.run_uuid).is_effective_attempt
    valid = batch(
        key, retry_of_uuid=attempt.run_uuid, attempt_seq=2, idempotency_key=f"retry-{key}"
    )
    assert eval_api.get_run_status(eval_api.trigger_run(valid).run_uuid).is_effective_attempt
