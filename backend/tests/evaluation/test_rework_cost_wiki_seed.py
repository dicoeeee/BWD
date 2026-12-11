import subprocess
import sys

import pytest
from gate_fixtures import gate_batch
from sqlalchemy.orm import Session

from bwd.kernel.models.evaluation import EvalBatchManifest
from bwd.kernel.settings import ROOT
from bwd.ports.common import TokenUsage

__all__ = ["gate_batch"]


@pytest.mark.parametrize(
    ("pairs", "base", "candidate", "token_gain"),
    [(7, 230, 207, False), (21, 1510, 1661, True)],
    ids=["exact-ten-percent-drop", "exact-ten-percent-growth"],
)
def test_cost_tolerance_uses_exact_paired_totals(gate_batch, pairs, base, candidate, token_gain):
    b = gate_batch
    b.add(b.sample)
    b.start(pairs)
    for i in range(pairs):
        for side, total in (("baseline", base), ("candidate", candidate)):
            duration = total // pairs + int(i < total % pairs)
            token_count = 50 if token_gain and side == "candidate" else 100
            b.change(
                side,
                i + 1,
                duration_sec=duration,
                token_usage=TokenUsage(
                    input_tokens=token_count, output_tokens=0, cache_read_tokens=0
                ),
            )
    report = b.report()
    assert report.gate_status == "PASS", report.gate_report_json["gate_reasons"]
    assert report.gate_report_json["cost_means"]["duration_sec"] == {
        "baseline": base / pairs,
        "candidate": candidate / pairs,
    }
    run = b.get()
    b.change(duration_sec=run.duration_sec + 1)
    assert b.report().gate_status == "BLOCK"


@pytest.mark.parametrize(
    ("baseline", "candidate", "expected"),
    [
        ({"page_id": "p", "revision": "r1"}, {"wiki_page_id": "p", "version": "r1"}, "PASS"),
        (
            {"wiki_page_id": "p", "version": "r1"},
            {"wiki_page_id": "p", "version": "r2"},
            "PENDING_REVIEW",
        ),
        (
            {"page_id": "   ", "revision": "r1"},
            {"page_id": "   ", "revision": "r1"},
            "PENDING_REVIEW",
        ),
        ({"page_id": "p", "revision": " "}, {"page_id": "p", "revision": " "}, "PENDING_REVIEW"),
        (
            {"page_id": "  ", "wiki_page_id": "p", "revision": " ", "version": "r1"},
            {"wiki_page_id": "p", "version": "r1"},
            "PASS",
        ),
    ],
)
def test_wiki_receipts_accept_tool_fields_and_reject_blank_identifiers(
    gate_batch, baseline, candidate, expected
):
    b = gate_batch
    b.add(b.sample)
    b.start()
    for side, source in (("baseline", baseline), ("candidate", candidate)):
        b.change(side, actual_case_sources=({"case_source_id": "corp-wiki", **source},))
    assert b.report().gate_status == expected


def test_demo_reset_restores_only_the_demo_gate_review(no_history_eval_client, demo_targets):
    engine, _, _ = demo_targets
    eval_client = no_history_eval_client
    seed = [sys.executable, str(ROOT / "scripts/seed_demo.py")]
    subprocess.run(seed, cwd=ROOT, check=True)
    api = "/api/v1/eval"
    batch = "demo-gate-09"
    other = "other-reviewed-batch"
    detail = eval_client.get(f"{api}/batches/{batch}").json()
    body = {
        key: detail[key]
        for key in (
            "dataset_version",
            "dataset_manifest_sha256",
            "baseline_skill_ref",
            "candidate_skill_ref",
            "s8b_passed",
            "s8b_receipt_id",
            "s8b_generic_skill_sha256",
            "s8b_enterprise_bundle_sha256",
            "gate_rule_version",
            "optimization_goal",
        )
    }
    body.update(
        batch_run_id=other,
        policy_migrations=[
            dict(
                sample_id="demo-gate-policy",
                baseline_sample_version=1,
                candidate_sample_version=2,
                confirmed=True,
            )
        ],
    )
    assert eval_client.post(f"{api}/batches", json=body).status_code == 409
    # A separate exploration can use the one-sample recording to exercise independent review.
    created = eval_client.post(f"{api}/batches", json=body | {"is_standard_release": False})
    assert created.is_success, created.text

    def finding(batch_id):
        response = eval_client.get(f"{api}/findings", params={"batch_run_id": batch_id})
        response.raise_for_status()
        (hit,) = response.json()
        return hit

    for batch_id in (batch, other):
        hit = finding(batch_id)
        result = eval_client.post(
            f"{api}/findings/{hit['finding_id']}/review",
            json={
                "state": "false_positive_waived",
                "waiver_reason": "demonstration override",
            },
        )
        assert result.is_success, result.text
    other_review = finding(other)
    subprocess.run(seed, cwd=ROOT, check=True)
    assert finding(batch)["state"] == "false_positive_waived"
    subprocess.run([*seed, "--reset"], cwd=ROOT, check=True)
    with Session(engine) as db:
        assert db.get_one(EvalBatchManifest, batch).gate_status == "PENDING_REVIEW"
        assert db.get_one(EvalBatchManifest, other).gate_status == "PASS"
    restored = finding(batch)
    assert restored["state"] == "rule_triggered"
    assert restored["reviewed_by"] is restored["reviewed_at"] is restored["waiver_reason"] is None
    assert finding(other) == other_review
