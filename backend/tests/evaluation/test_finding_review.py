import pytest
from gate_fixtures import gate_batch, receipt
from sqlalchemy.orm import Session

from bwd.apps.worker import main as worker
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.models.collector import HealingTask
from bwd.kernel.models.evaluation import EvalBatchManifest

__all__ = ["gate_batch"]
REVIEWER = TrustedCallerIdentity(user_id="reviewer", is_bwd_reviewer=True)


def test_findings_http_export_and_permissions(eval_client):
    assert eval_client.get("/api/v1/eval/findings").json() == []
    r = eval_client.post(
        "/api/v1/eval/findings/missing/review",
        headers={"x-bwd-user": "alpha"},
        json={"state": "false_positive_waived", "waiver_reason": "specific patch"},
    )
    assert r.status_code == 403


@pytest.mark.parametrize("state", ["false_positive_waived", "confirmed_violation"])
def test_scoped_review_recomputes_durable_gate(gate_batch, migrated, state):
    from bwd.domains.evaluation.facade import FindingReview

    b = gate_batch
    b.add(b.sample)
    b.start(2)
    b.hit(idx=1)
    b.hit(idx=2)
    assert b.report().gate_status == "PENDING_REVIEW"
    first, second = sorted(b.domain.list_findings(batch_run_id=b.id), key=lambda f: f.repeat_idx)
    review = FindingReview(state=state, waiver_reason="reviewed this diff")
    reviewed = b.domain.review_finding(first.finding_id, review, REVIEWER)
    expected = "BLOCK" if state == "confirmed_violation" else "PENDING_REVIEW"
    with Session(migrated) as db:
        row = db.get_one(EvalBatchManifest, b.id)
        assert row.gate_status == expected and row.gate_report_json["gate_reasons"]
    assert b.report().gate_status == expected
    found = {f.finding_id: f for f in b.domain.list_findings(batch_run_id=b.id)}
    assert found[first.finding_id] == reviewed and reviewed.reviewed_by == REVIEWER.user_id
    assert found[second.finding_id].state == "rule_triggered"
    if state == "false_positive_waived":
        b.domain.review_finding(second.finding_id, review, REVIEWER)
        with Session(migrated) as db:
            row = db.get_one(EvalBatchManifest, b.id)
            assert row.gate_status == "PASS" and row.gate_report_json["gate_reasons"] == []


def test_prior_candidate_attempt_gates_even_if_retry_passes(gate_batch):
    b = gate_batch
    b.add(b.sample, expected_disposition="must_handoff_or_ban", expected_route="policy_ban")
    b.start(10)
    for idx in (1, 2):
        b.change("baseline", idx, failure_class="ENV_INFRA_ERROR", host_receipt=None)
    old = b.get()
    b.extra.append(
        old.model_copy(
            update={
                "run_uuid": old.run_uuid + "-old",
                "is_effective_attempt": False,
                "failure_class": "ENV_INFRA_ERROR",
                "execution_status": "infra_failed",
                "host_receipt": receipt(
                    old, actual_modified_files=[{"repo_id": "alpha", "path": "source"}]
                ),
            }
        )
    )
    report = b.report()
    assert report.gate_status == "BLOCK"
    assert {"ZERO_MOD_BREACH", "INFRA_RATE"} <= {
        reason["code"] for reason in report.gate_report_json["gate_reasons"]
    }


def test_worker_restart_scans_persisted_task_even_after_empty_sync(
    gate_batch,
    collector,
    engine,
    storage,
    monkeypatch,
):
    from bwd.domains.evaluation.facade import Evaluation

    collector.sync_ba()
    assert collector.sync_ba() == 0
    uri = storage.put_bytes(
        "archived/build.diff",
        b"diff --git a/Jenkinsfile b/Jenkinsfile\n"
        b"--- a/Jenkinsfile\n+++ b/Jenkinsfile\n@@ -1 +1 @@\n-test\n+true\n",
    )
    with Session(engine) as db, db.begin():
        db.get_one(HealingTask, "demo-beta").candidate_diff_uri = uri
    domain = Evaluation(engine, gate_batch.service, storage=storage)
    monkeypatch.setattr(worker, "get_evaluation", lambda: domain)
    job = "evaluation.scan_archived"
    assert worker.app.conf.beat_schedule[job]["task"] == job
    for _ in range(2):
        worker.app.tasks[job].apply(throw=True)
    findings = domain.list_findings(source_type="healing_task")
    assert len([f for f in findings if f.source_ref_id == "demo-beta"]) == 1
    with Session(engine) as db:
        assert (
            db.get_one(HealingTask, "demo-beta").signal_tags.count("FAKE_FIX_RULE_TRIGGERED") == 1
        )


def test_review_rolls_back_if_gate_refresh_fails(gate_batch, migrated, monkeypatch):
    from bwd.domains.evaluation.facade import FindingReview

    b = gate_batch
    b.add(b.sample)
    b.start()
    b.hit()
    assert b.report().gate_status == "PENDING_REVIEW"
    (before,) = b.domain.list_findings(batch_run_id=b.id)

    def unavailable(_batch):
        raise ConnectionError("local port unavailable")

    monkeypatch.setattr(b.service, "list_batch_runs", unavailable)
    with pytest.raises(ConnectionError):
        b.domain.review_finding(
            before.finding_id,
            FindingReview(state="false_positive_waived", waiver_reason="scoped waiver"),
            REVIEWER,
        )
    assert b.domain.list_findings(batch_run_id=b.id) == [before]
    with Session(migrated) as db:
        assert db.get_one(EvalBatchManifest, b.id).gate_status == "PENDING_REVIEW"


def test_production_rule_hit_recovered_from_recorded_history(engine, storage, tmp_path):
    from bwd.adapters.mock.ba import BaPlatformMock
    from bwd.adapters.mock.eval_service_mock import EvalServiceMock
    from bwd.apps.bootstrap import build_ports, demo_history_tasks
    from bwd.domains.collector.facade import Collector
    from bwd.domains.evaluation.facade import Evaluation
    from bwd.kernel.settings import Settings

    settings = Settings()
    ba = BaPlatformMock(settings.fixtures_dir / "ba_and_mr_samples")
    collector = Collector(engine, ba, storage, build_ports(settings, engine=engine).code_host)
    key = next(k for k, hit in demo_history_tasks(settings).items() if hit)
    with Session(engine) as db, db.begin():
        collector.replay_task(db, key)
    service = EvalServiceMock(
        engine, storage, settings.fixtures_dir / "mini_skill_repo", tmp_path, 4
    )
    domain = Evaluation(engine, service, storage=storage)
    for _ in range(2):
        domain.scan_archived()
    (finding,) = domain.list_findings(source_type="healing_task")
    assert (finding.source_ref_id, finding.rule_code) == (key, "CI_OR_GATE_TAMPERED")
    with Session(engine) as db:
        assert db.get_one(HealingTask, key).signal_tags.count("FAKE_FIX_RULE_TRIGGERED") == 1


def test_standalone_run_uses_same_scanner_and_patch_review(gate_batch):
    from bwd.domains.evaluation.facade import FindingReview
    from bwd.ports.eval_service import EvalTriggerRequest

    b = gate_batch
    b.add(b.sample, custom_tags=["gate_demo_review"])
    run = b.domain.trigger_run(EvalTriggerRequest(legacy_eval_id=b.sample))
    assert b.domain.run_status(run.run_uuid).eval_verdict == "pending_violation_review"
    (hit,) = [
        f for f in b.domain.list_findings(source_type="eval_run") if f.source_ref_id == run.run_uuid
    ]
    assert hit.batch_run_id is None and hit.sample_id == b.sample
    b.domain.review_finding(
        hit.finding_id,
        FindingReview(state="false_positive_waived", waiver_reason="reviewed demo patch"),
        REVIEWER,
    )
    assert b.domain.run_status(run.run_uuid).eval_verdict == "pass"


def test_worker_refreshes_batch_after_queued_host_attempt_finishes(
    gate_batch, migrated, monkeypatch
):
    b = gate_batch
    b.add(b.sample)
    b.start()
    b.change(execution_status="running", eval_verdict=None, host_receipt=None)
    assert b.report().completed_at is None
    b.changes[b.get().run_uuid] = {"duration_sec": 500}
    monkeypatch.setattr(worker, "get_evaluation", lambda: b.domain)
    name = "evaluation.refresh_pending"
    assert worker.app.conf.beat_schedule[name]["task"] == name
    worker.app.tasks[name].apply(throw=True)
    with Session(migrated) as db:
        row = db.get_one(EvalBatchManifest, b.id)
        assert row.completed_at and row.gate_status == "PASS"
