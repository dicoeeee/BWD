from datetime import timedelta

import pytest
from gate_fixtures import GateBatch
from s8_fixtures import candidate, checked
from skill_fixtures import DEFAULT, EVAL, MR, exchange
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_tiered import add, submission

from bwd.adapters.mock.eval_service_mock import EvalServiceMock
from bwd.kernel.enums import EntryScenario, OuterFinalStatus
from bwd.kernel.errors import NotFoundError
from bwd.kernel.models import HealingRound, HealingTask
from bwd.kernel.models.legacy_eval import EvalRun
from bwd.ports.ba import BaRound
from bwd.ports.eval_service import EvalTriggerRequest


def test_missing_exact_versions_cannot_supply_host_pass(
    http, engine, s8_repos, monkeypatch, snapshot
):
    proof = candidate(http, s8_repos)
    add(http, "shared-p0", "shared", tier="generic", grade="p0_must_pass")
    add(http, "alpha-p0", grade="p0_must_pass")
    dataset = checked(http.post(EVAL + "/datasets/freeze", json={"dataset_version": "missing-ds"}))
    batch_url = EVAL + "/batches/missing-versions"
    checked(http.post(EVAL + "/batches", json=submission(dataset, proof, "missing-versions")))
    with Session(engine) as db:
        raw = [
            (r.run_uuid, r.sample_id, r.actual_sample_version, r.eval_verdict)
            for r in db.scalars(
                select(EvalRun).filter_by(batch_run_id="missing-versions", arm="candidate")
            )
        ]
    assert len(raw) == 2 and all(row[2:] == (1, "pass") for row in raw)
    before = checked(http.get(batch_url))["gate_report_json"]["tier_breakdown"]
    assert (
        before["entry_pass_counts"][MR],
        before["generic"]["passed"],
        before["scoped"]["passed"],
    ) == (2, 1, 1)

    reads = set()

    def missing_dataset(self, request):
        raise NotFoundError("Frozen dataset temporarily unavailable")

    def missing_version(self, sample_id, version):
        reads.add((sample_id, version))
        raise NotFoundError("Exact sample version temporarily unavailable")

    with monkeypatch.context() as unavailable:
        unavailable.setattr(EvalServiceMock, "query_samples", missing_dataset)
        unavailable.setattr(EvalServiceMock, "get_sample_version", missing_version)
        response = http.get(batch_url)
        runs = [http.get(EVAL + "/runs/" + row[0]) for row in raw]
        detail = checked(response)
        gate = detail["gate_report_json"]
        counts = gate["tier_breakdown"]
        assert reads == {("shared-p0", 1), ("alpha-p0", 1)}
        assert "SAMPLE_EVIDENCE" in {reason["code"] for reason in gate["gate_reasons"]}
        actual = (
            {r["eval_verdict"] for r in detail["runs"] if r["arm"] == "candidate"},
            {checked(r)["eval_verdict"] for r in runs},
            counts["entry_pass_counts"][MR],
            counts["generic"]["passed"],
            counts["scoped"]["passed"],
        )
        assert actual == ({"inconclusive"}, {"inconclusive"}, 0, 0, 0)
        assert MR in gate["uncovered_slices"] and detail["gate_status"] != "PASS"
        assert gate["effective_pairs"] == 0
        assert {"GENERIC_P0_EVIDENCE", "SCOPED_P0_EVIDENCE", "NO_PASSING_ENTRY"} <= {
            reason["code"] for reason in gate["gate_reasons"]
        }
    recovered = checked(http.get(batch_url))["gate_report_json"]["tier_breakdown"]
    assert recovered == before
    snapshot(
        "missing-version",
        dict(
            raw=raw,
            before=before,
            missing=exchange(response),
            single_runs=[exchange(r) for r in runs],
            recovered=recovered,
        ),
    )


@pytest.mark.parametrize("denied", [False, True])
def test_standalone_missing_sample_keeps_visible_host_denials(
    engine, storage, tmp_path, monkeypatch, denied
):
    b = GateBatch(engine, storage, tmp_path, monkeypatch)
    b.add(b.sample)
    run_id = b.service.trigger_run(EvalTriggerRequest(legacy_eval_id=b.sample)).run_uuid
    raw = b.service.get_run_status(run_id)
    assert raw.eval_verdict == "pass" and raw.host_receipt is not None
    if denied:
        raw = raw.model_copy(update={"manifest_parity_verified": False})
        monkeypatch.setattr(b.service, "get_run_status", lambda _: raw)

    def missing_version(sample_id, version):
        raise NotFoundError("Exact sample version temporarily unavailable")

    monkeypatch.setattr(b.service, "get_sample_version", missing_version)
    status = b.domain.run_status(run_id)
    assert status.eval_verdict == ("capability_fail" if denied else "inconclusive")
    assert status.manifest_parity_verified is (False if denied else None)


def test_replacing_outer_run_drops_only_the_old_receipt(ba, collector, engine, snapshot):
    original = ba.get_task_bundle("demo-alpha")
    base = original.rounds[0].model_dump(
        mode="json", exclude={"outer_verify_run_id", "outer_verify_status"}
    )

    def publish(day, final, **receipt):
        task = original.task.model_copy(
            update=dict(
                entry_scenario=EntryScenario.VERSION_PIPELINE,
                mr_iid=None,
                mr_ref=None,
                ba_updated_at=original.task.ba_updated_at + timedelta(days=day),
                outer_final_status=OuterFinalStatus(final),
            )
        )
        bundle = original.model_copy(
            update=dict(
                task=task, skill_id=DEFAULT, rounds=(BaRound.model_validate(base | receipt),)
            )
        )
        ba.publish(bundle)
        collector.sync_ba()
        with Session(engine) as db:
            row = db.get_one(HealingRound, (task.healing_task_id, 1))
            return (
                row.outer_verify_run_id,
                row.outer_verify_status,
                list(db.get_one(HealingTask, task.healing_task_id).signal_tags),
            )

    first = publish(10, "success", outer_verify_run_id="A", outer_verify_status="success")
    same = publish(11, "success", outer_verify_run_id="A")
    assert same == first and "SINGLE_ROUND_CLEAN_PASS" in first[2]
    replacement = publish(12, "no_receipt", outer_verify_run_id="B")
    assert (replacement[:2], "SINGLE_ROUND_CLEAN_PASS" in replacement[2]) == (("B", None), False)
    late = publish(13, "success", outer_verify_status="success")
    assert late[:2] == ("B", "success") and "SINGLE_ROUND_CLEAN_PASS" in late[2]
    failed = publish(14, "failed", outer_verify_run_id="C", outer_verify_status="failed")
    assert failed[:2] == ("C", "failed") and "SINGLE_ROUND_CLEAN_PASS" not in failed[2]
    snapshot(
        "outer-run-replacement",
        dict(first=first, same=same, replacement=replacement, late=late, failed=failed),
    )
