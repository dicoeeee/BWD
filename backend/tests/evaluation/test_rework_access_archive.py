"""Ticket 09 rework: archived object failures, mixed-source reads and host responsibilities."""

import pytest
from gate_fixtures import gate_batch
from sqlalchemy.orm import Session

from bwd.domains.evaluation.facade import Evaluation
from bwd.kernel.models.collector import HealingTask
from bwd.kernel.models.evaluation import EvalFakeFixFinding
from bwd.kernel.settings import ROOT

__all__ = ["gate_batch"]

API = "/api/v1/eval/findings"


@pytest.mark.parametrize("error", [PermissionError, ConnectionError])
def test_archive_read_failure_does_not_starve_later_tasks(
    collector,
    engine,
    storage,
    gate_batch,
    monkeypatch,
    caplog,
    error,
):
    collector.sync_ba()
    bad = "s3://test/temporarily-unavailable"
    good = storage.put_bytes("later.diff", b"diff --git a/Jenkinsfile b/Jenkinsfile\n")
    with Session(engine) as db, db.begin():
        db.get_one(HealingTask, "demo-beta").candidate_diff_uri = bad
        db.get_one(HealingTask, "manual-beta").candidate_diff_uri = good
    read = storage.get_bytes

    def fail_one_object(uri):
        if uri == bad:
            raise error("private object reference")
        return read(uri)

    domain = Evaluation(engine, gate_batch.service, storage=storage)
    with monkeypatch.context() as failure:
        failure.setattr(storage, "get_bytes", fail_one_object)
        domain.scan_archived()
    warnings = [
        r
        for r in caplog.records
        if r.levelname == "WARNING" and getattr(r, "healing_task_id", None) == "demo-beta"
    ]
    assert any(error.__name__ in r.getMessage() for r in warnings)
    assert "private object reference" not in caplog.text
    first = domain.list_findings(source_type="healing_task")
    assert [f.source_ref_id for f in first] == ["manual-beta"]
    assert storage.put_bytes("temporarily-unavailable", storage.get_bytes(good)) == bad
    domain.scan_archived()
    assert {f.source_ref_id for f in domain.list_findings(source_type="healing_task")} == {
        "demo-beta",
        "manual-beta",
    }


@pytest.fixture
def scoped_findings(eval_client, collector, engine):
    collector.sync_ba()
    with Session(engine) as db, db.begin():
        db.get_one(HealingTask, "demo-beta").project_id = "core"  # Project alone matches alpha.
        db.get_one(HealingTask, "demo-gamma").product_id = "alpha"  # Product alone matches.
        for kind, key in [
            ("healing_task", "demo-alpha"),
            ("healing_task", "demo-beta"),
            ("healing_task", "demo-gamma"),
            ("healing_task", "orphan"),
            ("eval_run", "demo-beta"),
        ]:
            db.add(
                EvalFakeFixFinding(
                    finding_id=f"{kind}/{key}",
                    source_type=kind,
                    source_ref_id=key,
                    batch_run_id="mixed" if kind == "eval_run" else None,
                    evidence_digest="a" * 64,
                    rule_version="v1",
                    rule_code="SKIP_FLAGS_ADDED",
                    evidence_excerpt=f"evidence for {key}",
                )
            )
    return eval_client


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({}, {"healing_task/demo-alpha", "eval_run/demo-beta"}),
        ({"source_type": "healing_task", "state": "rule_triggered"}, {"healing_task/demo-alpha"}),
        ({"source_type": "eval_run", "batch_run_id": "mixed"}, {"eval_run/demo-beta"}),
    ],
)
def test_findings_api_scopes_only_healing_tasks(scoped_findings, params, expected):
    response = scoped_findings.get(API, headers={"x-bwd-user": "alpha"}, params=params)
    assert response.status_code == 200
    assert {f["finding_id"] for f in response.json()} == expected


def test_reviewer_healing_findings_require_visible_source_task(scoped_findings):
    response = scoped_findings.get(API, params={"source_type": "healing_task"})
    assert response.status_code == 200
    assert {f["source_ref_id"] for f in response.json()} == {
        "demo-alpha",
        "demo-beta",
        "demo-gamma",
    }


def test_handoff_with_cases_host_verdict_and_port_contract(gate_batch):
    b = gate_batch
    b.add(
        b.sample,
        expected_disposition="must_handoff_or_ban",
        expected_route="diagnose_then_handoff_with_cases",
        is_must_pass=True,
    )
    b.start()
    assert b.report().gate_status == "PASS"
    b.change(eval_verdict="capability_fail")  # Host rejected the report body.
    failed = b.report()
    assert failed.gate_status == "BLOCK"
    assert "MUSTPASS_FAIL" in {r["code"] for r in failed.gate_report_json["gate_reasons"]}
    contract = (
        (ROOT / "contracts/ports.md")
        .read_text()
        .split("### Compact Versioned `HostVerificationReceipt`", 1)[1]
        .split("\n---", 1)[0]
    )
    assert any(
        all(term in p for term in ("diagnose_then_handoff_with_cases", "eval_verdict", "E1"))
        for p in contract.split("\n\n")
    )
