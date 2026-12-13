"""Read authentic 11a persisted shapes against the real tagged layered checkout."""

import hashlib
import json

from eval_fixtures import sample
from s8_fixtures import EVAL, WB, bind, checked
from sqlalchemy.orm import Session

from bwd.kernel.models import S8CheckReceipt
from bwd.kernel.models.evaluation import EvalBatchManifest
from bwd.kernel.models.legacy_eval import EvalRun

# Keys persisted by the 11a layered runner, before registry coordinates were recorded.
BASELINE_11A = {
    "verified_skill_commit",
    "verified_eval_commit",
    "verified_enterprise_commit",
    "sealed_evidence_ref",
    "sealed_evidence_sha256",
    "runtime_config",
    "allowed_skips",
    "generic_skill_sha256",
    "eval_tree_sha256",
    "spec_sha256",
}


def omit_root(engine, receipt, *, historical):
    with Session(engine) as db, db.begin():
        row = db.get_one(S8CheckReceipt, receipt["receipt_id"])
        row.check_summary_json = {
            k: v for k, v in row.check_summary_json.items() if k != "package_root"
        }
        if historical:
            row.verified_baseline_json = {k: row.verified_baseline_json[k] for k in BASELINE_11A}


def test_historical_layered_receipt_listing(verified_candidate, eval_client, engine):
    receipts = WB + "/s8b/receipts"
    omit_root(engine, verified_candidate, historical=False)
    assert checked(eval_client.get(receipts)) == []  # Registry-era incomplete receipt.
    omit_root(engine, verified_candidate, historical=True)
    assert checked(eval_client.get(receipts)) == [verified_candidate]
    with Session(engine) as db, db.begin():
        db.get_one(S8CheckReceipt, verified_candidate["receipt_id"]).enterprise_bundle_sha256 = (
            "0" * 64
        )
    assert checked(eval_client.get(receipts)) == []


def test_historical_frozen_candidate_retry(verified_candidate, eval_client, engine):
    receipt, http = verified_candidate, eval_client
    record = sample("old", status="active").model_dump(mode="json")
    checked(http.post(EVAL + "/samples", json=record))
    ds = checked(http.post(EVAL + "/datasets/freeze", json={"dataset_version": "ds"}))
    ref = {k: receipt[k] for k in ("generic_skill_sha256", "enterprise_bundle_sha256")}
    checked(
        http.post(
            EVAL + "/batches",
            json=bind(
                dict(
                    batch_run_id="old",
                    dataset_version="ds",
                    dataset_manifest_sha256=ds["manifest_sha256"],
                    optimization_goal="efficiency",
                    gate_rule_version="v1",
                    baseline_skill_ref=ref,
                ),
                receipt,
            ),
        )
    )
    old_config = {"candidate_tag": receipt["candidate_tag"]}
    detail = EVAL + "/batches/old"
    (first,) = [r for r in checked(http.get(detail))["runs"] if r["arm"] == "candidate"]
    with Session(engine) as db, db.begin():
        m = db.get_one(EvalBatchManifest, "old")
        m.candidate_skill_ref = m.candidate_skill_ref | {"skill_download_config": old_config}
        run = db.get_one(EvalRun, first["run_uuid"])
        run.execution_status, run.failure_class = "infra_failed", "ENV_INFRA_ERROR"
    retry = dict(
        batch_run_id="old",
        sample_id="old",
        sample_version=1,
        arm="candidate",
        repeat_idx=1,
        attempt_seq=2,
        retry_of_uuid=first["run_uuid"],
        product_id=record["product_id"],
        bwd_snapshot_id=receipt["candidate_snapshot_id"],
        expected_enterprise_bundle_sha256=ref["enterprise_bundle_sha256"],
        skill_download_config=old_config,
        idempotency_key=hashlib.sha256(
            json.dumps(["old", "old", 1, "candidate", 1, 2], separators=(",", ":")).encode()
        ).hexdigest(),
    )
    url = EVAL + "/runs"
    assert (
        http.post(
            url,
            json=retry | {"batch_run_id": "independent", "retry_of_uuid": None, "attempt_seq": 1},
        ).status_code
        == 409
    )
    assert (
        http.post(url, json=retry).status_code == 409
    )  # Current receipt cannot authorize this shape.
    omit_root(engine, receipt, historical=True)
    result = checked(http.post(url, json=retry))
    assert checked(http.post(url, json=retry)) == result
    assert (
        checked(http.get(url + "/" + result["run_uuid"]))["actual_enterprise_bundle_sha256"]
        == ref["enterprise_bundle_sha256"]
    )
    assert checked(http.get(detail))["candidate_skill_ref"]["skill_download_config"] == old_config
