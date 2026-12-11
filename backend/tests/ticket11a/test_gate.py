import pytest
from gate_fixtures import GateBatch, receipt
from sqlalchemy import text


@pytest.mark.parametrize("failure", ["host", "both_failed"])
def test_declared_entry_needs_final_candidate_pass(engine, storage, tmp_path, monkeypatch, failure):
    b = GateBatch(engine, storage, tmp_path, monkeypatch)
    b.add(b.sample)
    b.start()
    for side in ("candidate",) if failure == "host" else ("baseline", "candidate"):
        run = b.get(side)
        b.change(side, host_receipt=receipt(run, build_exit_code=2))
    report = b.report()
    gate = report.gate_report_json
    final = next(r for r in report.runs if r.arm == "candidate")
    raw = b.get("candidate")
    assert raw.eval_verdict == "pass" and final.eval_verdict != "pass"
    assert "mr_pipeline" in gate["uncovered_slices"] and report.gate_status == "BLOCK"
    assert gate["tier_breakdown"]["entry_pass_counts"]["mr_pipeline"] == 0


@pytest.mark.parametrize("policy", ["null", "unknown", "incomplete"])
def test_corrupt_new_standard_policy_never_passes(engine, storage, tmp_path, monkeypatch, policy):
    b = GateBatch(engine, storage, tmp_path, monkeypatch)
    b.add(b.sample)
    b.start()
    expression = {
        "null": "NULL",
        "unknown": """'{"policy_version":"v7"}'::jsonb""",
        "incomplete": "selection_policy_json - 'required_generic_p0_refs'",
    }[policy]
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE eval_batch_manifests SET selection_policy_json="
                + expression
                + " WHERE batch_run_id=:id"
            ),
            {"id": b.id},
        )
    report = b.report()
    assert report.gate_status != "PASS"
    assert any(r["code"] == "SELECTION_POLICY" for r in report.gate_report_json["gate_reasons"])


def test_http_report_uses_persisted_host_verification(http, s8_repos, engine, snapshot):
    from s8_fixtures import candidate, checked
    from skill_fixtures import DEFAULT, EVAL, MR, SKILLS, exchange
    from sqlalchemy.orm import Session
    from test_tiered import add, submission

    from bwd.kernel.dtos import HostVerificationReceipt
    from bwd.kernel.models.legacy_eval import EvalRun

    proof = candidate(http, s8_repos)
    bindings = checked(http.get(f"{SKILLS}/{DEFAULT}/bindings"))
    for binding in bindings:
        if binding["entry_scenario"] != MR:
            checked(
                http.patch(
                    f"{SKILLS}/{DEFAULT}/bindings/" + binding["binding_id"],
                    json={"status": "inactive"},
                )
            )
    checked(http.patch(f"{SKILLS}/{DEFAULT}", json={"supported_entry_scenarios": [MR]}))
    add(http, "one-pair")
    dataset = checked(http.post(EVAL + "/datasets/freeze", json={"dataset_version": "host-ds"}))
    body = submission(dataset, proof, "host-proof")
    body["baseline_skill_ref"] = {
        **body["baseline_skill_ref"],
        "skill_download_config": {"candidate_tag": proof["candidate_tag"]},
    }
    created = http.post(EVAL + "/batches", json=body)
    assert created.status_code == 200, created.text
    # Exercise independent host verification: the service kept its pass despite a failed build.
    with Session(engine) as db, db.begin():
        rows = db.query(EvalRun).filter_by(batch_run_id="host-proof").all()
        assert len(rows) == 2
        for row in rows:
            proof_json = dict(row.host_receipt_json, build_exit_code=2)
            proof_json.pop("receipt_digest")
            row.host_receipt_json = HostVerificationReceipt.model_validate(proof_json).model_dump(
                mode="json"
            )
    with engine.connect() as db:
        raw = [
            dict(r)
            for r in db.execute(
                text(
                    "SELECT arm,run_uuid,eval_verdict,is_effective_attempt,actual_sample_version,"
                    "actual_enterprise_bundle_sha256,host_receipt_json FROM legacy_eval.eval_runs "
                    "WHERE batch_run_id='host-proof' ORDER BY arm"
                )
            ).mappings()
        ]
    assert [r["eval_verdict"] for r in raw] == ["pass", "pass"]
    final = http.get(EVAL + "/batches/host-proof")
    detail = checked(final)
    report = detail["gate_report_json"]
    assert report["tier_breakdown"]["entry_pass_counts"] == {MR: 0}
    assert report["effective_pairs"] == 1 and report["uncovered_slices"] == [MR]
    assert detail["gate_status"] == "BLOCK" and all(
        r["eval_verdict"] == "capability_fail" for r in detail["runs"]
    )
    snapshot(
        "no-pass-entry-block",
        dict(submit=exchange(created), service_rows=raw, refresh=exchange(final)),
    )
