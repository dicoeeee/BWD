"""A frozen batch owns its namespace even if the first dispatch is interrupted."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from eval_fixtures import REVIEWER, sample
from fastapi.testclient import TestClient
from s8_fixtures import bind

from bwd.apps import bootstrap
from bwd.apps.api.main import create_app
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.errors import ConflictError
from bwd.kernel.settings import ROOT, Settings
from bwd.ports.eval_service import DatasetFreezeRequest

API = "/api/v1/eval"


def trial_key(body):
    key = [
        body[key]
        for key in (
            "batch_run_id",
            "sample_id",
            "sample_version",
            "arm",
            "repeat_idx",
            "attempt_seq",
        )
    ]
    return hashlib.sha256(json.dumps(key, separators=(",", ":")).encode()).hexdigest()


@pytest.fixture
def calls(demo_targets, monkeypatch):
    engine, _, _ = demo_targets
    evaluation = bootstrap.build_evaluation(Settings(), engine=engine)
    service = evaluation.service
    service.upsert_sample(
        sample(
            "member",
            product_id="alpha",
            status="active",
            expected_disposition="must_handoff_or_ban",
        ),
        actor=REVIEWER,
    )
    service.upsert_sample(sample("member", product_id="beta", status="active"), actor=REVIEWER)
    service.upsert_sample(sample("other", status="active"), actor=REVIEWER)
    release = service.freeze_dataset_release(DatasetFreezeRequest(dataset_version="ds"))
    digest = compute_tree_digest(ROOT / "fixtures/mini_skill_repo")
    skill = {"generic_skill_sha256": digest, "enterprise_bundle_sha256": digest}
    baseline = {**skill, "model_id": "base-model", "skill_download_config": {"flag": True}}
    submission = {
        "batch_run_id": "fixed",
        "dataset_version": "ds",
        "dataset_manifest_sha256": release.manifest_sha256,
        "optimization_goal": "effectiveness",
        "is_standard_release": False,
        "rules": [{"filters": {"sample_id": "member"}}],
        "baseline_skill_ref": baseline,
        "candidate_skill_ref": skill,
        "baseline_snapshot_id": "base-snap",
        "candidate_snapshot_id": "new-snap",
        "policy_migrations": [
            {
                "sample_id": "member",
                "baseline_sample_version": 1,
                "candidate_sample_version": 2,
                "confirmed": True,
            }
        ],
        "gate_rule_version": "v1",
    }
    trial = {
        "batch_run_id": "fixed",
        "sample_id": "member",
        "sample_version": 1,
        "arm": "baseline",
        "repeat_idx": 1,
        "attempt_seq": 1,
        "product_id": "alpha",
        "bwd_snapshot_id": "base-snap",
        "model_id": "base-model",
        "skill_download_config": {"flag": True},
        "expected_enterprise_bundle_sha256": digest,
    }
    trial["idempotency_key"] = trial_key(trial)
    monkeypatch.setattr(bootstrap, "build_evaluation", lambda *a, **kw: evaluation)
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as client:
        yield client, service, submission, trial


def test_frozen_batch_run_payload_and_compliant_retries(calls, monkeypatch):
    client, service, submission, trial = calls
    trigger = service.trigger_run

    def unavailable(request):
        raise ConflictError("simulated queue interruption")

    with monkeypatch.context() as pause:
        pause.setattr(service, "trigger_run", unavailable)
        assert client.post(f"{API}/batches", json=submission).status_code == 409
    assert client.get(f"{API}/batches/fixed").json()["runs"] == []

    calls_to_writer = []

    def observed(request):
        calls_to_writer.append(request)
        return trigger(request)

    monkeypatch.setattr(service, "trigger_run", observed)
    changes = [
        {"sample_id": "other"},
        {"sample_version": 2},
        {"repeat_idx": 2},
        {"arm": "candidate"},
        {"model_id": "wrong"},
        {"product_id": "beta"},
        {"bwd_snapshot_id": "new-snap"},
        {"expected_enterprise_bundle_sha256": "0" * 64},
        {"skill_download_config": {"flag": 1}},
        {"idempotency_key": "unbound"},
    ]
    for change in changes:
        body = trial | change
        body["idempotency_key"] = change.get("idempotency_key", trial_key(body))
        assert client.post(f"{API}/runs", json=body).status_code == 409, change
    assert not calls_to_writer
    assert not service.list_batch_runs("fixed")

    service.mode = "infra_failed"
    first = client.post(f"{API}/runs", json=trial)
    assert first.status_code == 200
    assert client.post(f"{API}/runs", json=trial).json() == first.json()
    service.mode = "normal"
    retry = trial | {"attempt_seq": 2, "retry_of_uuid": first.json()["run_uuid"]}
    retry["idempotency_key"] = trial_key(retry)
    for change in (
        {"retry_of_uuid": "unknown"},
        {"bwd_snapshot_id": "new-snap"},
        {"idempotency_key": "unexpected"},
    ):
        assert client.post(f"{API}/runs", json=retry | change).status_code == 409
    second = client.post(f"{API}/runs", json=retry)
    assert second.status_code == 200
    assert client.post(f"{API}/runs", json=retry).json() == second.json()

    assert client.post(f"{API}/batches", json=submission).status_code == 200
    history = service.list_batch_runs("fixed")
    assert {(r.arm, r.sample_version, r.attempt_seq, r.is_effective_attempt) for r in history} == {
        ("baseline", 1, 1, False),
        ("baseline", 1, 2, True),
        ("candidate", 2, 1, True),
    }
    legacy = client.post(f"{API}/runs", json={"eval_id": "other"})
    assert legacy.status_code == 200 and len(service.list_batch_runs("fixed")) == 3


def test_independent_run_claim_and_first_freeze_cannot_share_a_batch_id(calls, monkeypatch):
    client, service, submission, trial = calls
    started, proceed = Event(), Event()
    trigger = service.trigger_run

    def paused(request):
        if request.sample_id == "other":
            started.set()
            assert proceed.wait(5)
        return trigger(request)

    monkeypatch.setattr(service, "trigger_run", paused)
    standalone = trial | {"sample_id": "other", "idempotency_key": "standalone"}
    with ThreadPoolExecutor(2) as workers:
        run = workers.submit(client.post, f"{API}/runs", json=standalone)
        assert started.wait(5)
        batch = workers.submit(client.post, f"{API}/batches", json=submission)
        try:
            with pytest.raises(TimeoutError):
                batch.result(timeout=0.15)
        finally:
            proceed.set()
        assert run.result(timeout=5).status_code == 200
        assert batch.result(timeout=5).status_code == 409
    assert client.get(f"{API}/batches/fixed").status_code == 404
    assert len(service.list_batch_runs("fixed")) == 1
    assert client.post(f"{API}/runs", json=standalone).json() == run.result().json()
    assert client.post(f"{API}/batches", json=submission).status_code == 409


def test_batch_id_lock_allows_single_connection_per_owner(
    verified_candidate, demo_targets, monkeypatch
):
    from sqlalchemy import create_engine

    from bwd.apps.api import evaluation as routes

    engine, _, _ = demo_targets

    def single_connection(_settings):
        return create_engine(engine.url, pool_size=1, max_overflow=0, pool_timeout=0.25)

    monkeypatch.setattr(routes, "create_db_engine", single_connection)
    with TestClient(
        create_app(), headers={"x-bwd-user": "reviewer"}, raise_server_exceptions=False
    ) as client:
        payload = sample("member", status="active").model_dump(mode="json")
        assert client.post(f"{API}/samples", json=payload).is_success
        release = client.post(f"{API}/datasets/freeze", json={"dataset_version": "single"}).json()
        digest = compute_tree_digest(ROOT / "fixtures/mini_skill_repo")
        skill = {"generic_skill_sha256": digest, "enterprise_bundle_sha256": digest}
        submitted = client.post(
            f"{API}/batches",
            json=bind(
                {
                    "batch_run_id": "locked",
                    "dataset_version": "single",
                    "dataset_manifest_sha256": release["manifest_sha256"],
                    "optimization_goal": "efficiency",
                    "gate_rule_version": "v1",
                    "baseline_skill_ref": skill,
                    "candidate_skill_ref": skill,
                },
                verified_candidate,
            ),
        )
        assert submitted.status_code == 200, submitted.text
        assert len(client.get(f"{API}/batches/locked").json()["runs"]) == 2


@pytest.mark.parametrize(
    ("failed_check", "expected_gate"),
    [(None, "INCONCLUSIVE"), ("zero_mod_verified", "BLOCK"), ("manifest_parity_verified", "BLOCK")],
)
def test_successful_retry_preserves_executed_hosts_corrupt_receipt(
    verified_candidate,
    calls,
    engine,
    failed_check,
    expected_gate,
):
    from sqlalchemy.orm import Session

    from bwd.kernel.models.legacy_eval import EvalRun

    client, service, request, trial = calls
    body = bind(request | {"optimization_goal": "efficiency"}, verified_candidate)
    assert client.post(f"{API}/batches", json=body).is_success
    arms = {r.arm: r.run_uuid for r in service.list_batch_runs("fixed")}
    with Session(engine) as db, db.begin():
        db.get_one(EvalRun, arms["baseline"]).duration_sec *= 2
        first = db.get_one(EvalRun, arms["candidate"])
        # The host ran the agent, then lost its receipt while archiving the attempt.
        assert first.token_usage["input_tokens"] > 0
        first.host_receipt_json = first.host_receipt_json | {"receipt_digest": "0" * 64}
        first.execution_status, first.eval_verdict = "infra_failed", "inconclusive"
        first.failure_class = "ENV_INFRA_ERROR"
        if failed_check:
            setattr(first, failed_check, False)
    prior = service.get_run_status(arms["candidate"])
    assert prior.host_receipt is None
    retry = trial | {
        "arm": "candidate",
        "sample_version": 2,
        "product_id": "beta",
        "model_id": None,
        "bwd_snapshot_id": verified_candidate["candidate_snapshot_id"],
        "expected_enterprise_bundle_sha256": verified_candidate["enterprise_bundle_sha256"],
        "skill_download_config": {"candidate_tag": verified_candidate["candidate_tag"]},
        "attempt_seq": 2,
        "retry_of_uuid": prior.run_uuid,
    }
    retry["idempotency_key"] = trial_key(retry)
    submitted = client.post(f"{API}/runs", json=retry)
    assert submitted.is_success, submitted.text
    detail = client.get(f"{API}/batches/fixed").json()
    assert detail["gate_status"] == expected_gate
    assert detail["gate_report_json"]["effective_pairs"] == 1
    assert "RECEIPT_EVIDENCE" in {r["code"] for r in detail["gate_report_json"]["gate_reasons"]}
    old = client.get(f"{API}/runs/{prior.run_uuid}").json()
    assert not old["is_effective_attempt"] and old["host_receipt"] is None
    if failed_check:
        assert old[failed_check] is False
