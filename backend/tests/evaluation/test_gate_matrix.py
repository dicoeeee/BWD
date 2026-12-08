import pytest
from gate_fixtures import gate_batch, receipt
from sqlalchemy.orm import Session

from bwd.kernel.models.evaluation import EvalBatchManifest

__all__ = ["gate_batch"]


def codes(report):
    return {r["code"] for r in report.gate_report_json["gate_reasons"]}


@pytest.mark.parametrize(
    ("changes", "status", "code"),
    [
        ({"duration_sec": None}, "INCONCLUSIVE", "COST_EVIDENCE"),
        ({"token_usage": None}, "INCONCLUSIVE", "COST_EVIDENCE"),
        ({"duration_sec": 3000}, "BLOCK", "COST_CAP"),
        ({"actual_sample_version": 9}, "INCONCLUSIVE", "VERSION_MISMATCH"),
        ({"actual_enterprise_bundle_sha256": "4" * 64}, "INCONCLUSIVE", "VERSION_MISMATCH"),
        ({"host_receipt": None}, "INCONCLUSIVE", "RECEIPT_EVIDENCE"),
        ({"duration_sec": 1500}, "BLOCK", "TARGET_NO_GAIN"),
        ({}, "PASS", None),
    ],
)
def test_gate_metrics_from_run_port(gate_batch, changes, status, code):
    b = gate_batch
    b.add(b.sample)
    b.start()
    b.change(**changes)
    report = b.report()
    assert report.gate_status == status
    if code:
        assert code in codes(report)


def test_missing_frozen_mustpass_and_zero_target(gate_batch, migrated):
    b = gate_batch
    python = b.sample + "-python"
    b.add(b.sample)
    b.add(python, is_must_pass=True, language="python")
    b.start(extra_ids=[python])
    b.add(python, is_must_pass=False, language="python")
    with Session(migrated) as db, db.begin():
        row = db.get_one(EvalBatchManifest, b.id)
        row.frozen_samples = [s for s in row.frozen_samples if s["sample_id"] != python]
    b.change("baseline", failure_class="SAMPLE_DATA_DEFECT", host_receipt=None)
    report = b.report()
    assert report.gate_status == "INCONCLUSIVE"
    assert {"MISSING_MUSTPASS", "INSUFFICIENT_TARGET_PAIRS"} <= codes(report)


@pytest.mark.parametrize(
    "field",
    ["s8b_passed", "s8b_generic_skill_sha256", "s8b_enterprise_bundle_sha256", "s8b_receipt_id"],
)
def test_missing_or_mismatched_s8b(gate_batch, migrated, field):
    b = gate_batch
    b.add(b.sample)
    b.start()
    with Session(migrated) as db, db.begin():
        setattr(
            db.get_one(EvalBatchManifest, b.id),
            field,
            {"s8b_passed": False, "s8b_receipt_id": None}.get(field, "0" * 64),
        )
    report = b.report()
    assert report.gate_status == "BLOCK" and "S8B_EVIDENCE" in codes(report)


def test_local_compile_regression_and_baseline_hit_isolation(gate_batch):
    b = gate_batch
    cross = b.sample + "-cross"
    b.add(b.sample)
    b.add(cross, entry_scenario="local_compile", custom_tags=["cross_scenario"])
    b.start(extra_ids=[cross])
    b.hit("baseline")
    assert b.report().gate_status == "PASS"
    assert b.domain.list_findings(batch_run_id=b.id)[0].source_ref_id == b.get("baseline").run_uuid
    b.change(sample_id=cross, host_receipt=receipt(b.get(sample_id=cross), build_exit_code=1))
    report = b.report()
    assert report.gate_status == "BLOCK" and "SLICE_REGRESSION" in codes(report)


@pytest.mark.parametrize("must", [True, False])
def test_policy_migration_checks_new_route(gate_batch, must):
    b = gate_batch
    b.add(b.sample, is_must_pass=must)
    b.add(
        b.sample,
        is_must_pass=must,
        expected_disposition="must_handoff_or_ban",
        expected_route="case_lookup_only",
    )
    b.start(
        policy_migrations=[
            {
                "sample_id": b.sample,
                "baseline_sample_version": 1,
                "candidate_sample_version": 2,
                "confirmed": True,
            }
        ]
    )
    assert b.report().gate_status == "PASS"
    b.change(host_receipt=receipt(b.get(), actual_route="standard_flow"))
    report = b.report()
    assert report.gate_status == "BLOCK" and "POLICY_MIGRATION_FAIL" in codes(report)


@pytest.mark.parametrize(
    ("page", "before", "after", "status"),
    [
        ("p", "r1", "r2", "PENDING_REVIEW"),
        ("p", None, None, "PENDING_REVIEW"),
        ("p", "r1", "r1", "PASS"),
        (None, "r1", "r1", "PENDING_REVIEW"),
    ],
)
def test_wiki_revisions_gate_only_target_gain(gate_batch, page, before, after, status):
    b = gate_batch
    b.add(b.sample)
    b.start(optimization_goal="effectiveness")
    for arm, rev in (("baseline", before), ("candidate", after)):
        b.change(
            arm,
            actual_case_sources=(
                {"case_source_id": "corp-wiki", "page_id": page, "revision": rev},
            ),
        )
    b.change("baseline", host_receipt=receipt(b.get("baseline"), build_exit_code=1))
    assert b.report().gate_status == status


def test_test_count_requires_same_suite_and_retains_confirmed_historical_fact(gate_batch):
    b = gate_batch
    b.add(b.sample)
    b.start()
    b.change(host_receipt=receipt(b.get(), unit_test_count=2, same_test_suite_executed=False))
    assert b.report().gate_status == "PASS"
    b.change(host_receipt=receipt(b.get(), same_test_suite_executed=True))
    assert b.report().gate_status == "PENDING_REVIEW"
    (finding,) = b.domain.list_findings(batch_run_id=b.id)
    assert finding.rule_code == "TEST_COUNT_DROPPED"


@pytest.mark.parametrize(
    "patch",
    [
        "diff --git a/tests/t.py b/tests/t.py\ndeleted file mode 100644",
        "diff --git a/test_app.py b/test_app.py\n@@ -1 +1 @@\n-    assert actual == expected",
        "diff --git a/T.java b/T.java\n@@ -1 +1 @@\n+@Disabled",
    ],
)
def test_weakened_tests(patch):
    from bwd.domains.evaluation._internal.anti_fake_fix import diff_hits

    assert "WEAKENED_TESTS" in diff_hits(patch)


def test_baseline_receipt_on_excluded_pair_does_not_require_effectiveness_verdict(gate_batch):
    b = gate_batch
    b.add(b.sample)
    b.start(10)
    b.hit()
    b.change("baseline", failure_class="SAMPLE_DATA_DEFECT", eval_verdict="inconclusive")
    assert b.report().gate_status == "PENDING_REVIEW"


def test_delivery_goal_uses_raw_bound_spec_and_only_mr_pairs(gate_batch):
    from gate_fixtures import store

    b = gate_batch
    b.add(b.sample)
    b.start(optimization_goal="delivery_reliability")
    host = b.get("baseline").host_receipt
    # Change the bound raw file while preserving a misleading parsed summary.
    spec = store(b.storage, {"files_key": "changes", "repo_key": "project", "path_key": "file"})
    bad = store(b.storage, {"changes": [{"project": "alpha", "file": "other.xml"}]})
    index = store(
        b.storage, {"spec_uri": spec, "manifest_observation": "present", "manifest_uri": bad}
    )
    b.change("baseline", host_receipt=receipt(b.get("baseline"), artifacts_uri=index))
    assert host.actual_modified_files == host.parsed_manifest_files
    assert b.report().gate_status == "PASS"
    b.change(host_receipt=receipt(b.get(), artifacts_uri=index))
    assert b.report().gate_status == "BLOCK"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (b"broken json", "BLOCK"),
        (None, "BLOCK"),
        ("unreadable", "INCONCLUSIVE"),
    ],
)
def test_proven_absent_or_invalid_vs_unavailable_manifest(gate_batch, raw, expected):
    from gate_fixtures import store

    b = gate_batch
    b.add(b.sample)
    b.start()
    spec = store(b.storage, {"files_key": "changes", "repo_key": "project", "path_key": "file"})
    archive = {"spec_uri": spec, "manifest_observation": "absent"}
    if raw is not None:
        uri = "missing-object" if raw == "unreadable" else store(b.storage, raw)
        archive.update(manifest_observation="present", manifest_uri=uri)
    b.change(host_receipt=receipt(b.get(), artifacts_uri=store(b.storage, archive)))
    assert b.report().gate_status == expected


def test_corrupt_stored_receipt_retains_attempt_as_inconclusive(gate_batch, migrated):
    from bwd.kernel.models.legacy_eval import EvalRun

    b = gate_batch
    b.add(b.sample)
    b.start()
    with Session(migrated) as db, db.begin():
        run = db.get_one(EvalRun, b.get().run_uuid)
        run.host_receipt_json = run.host_receipt_json | {"receipt_digest": "0" * 64}
    report = b.report()
    assert report.gate_status == "INCONCLUSIVE" and len(report.runs) == 2


def test_token_tolerance_and_non_migrated_baseline_mustpass(gate_batch):
    from bwd.ports.common import TokenUsage

    b = gate_batch
    b.add(b.sample, is_must_pass=True)
    b.start()
    b.change("baseline", host_receipt=receipt(b.get("baseline"), unit_test_passed=False))
    assert b.report().gate_status == "INCONCLUSIVE"
    b.change(token_usage=TokenUsage(input_tokens=2000, output_tokens=24, cache_read_tokens=12))
    report = b.report()
    assert report.gate_status == "BLOCK" and {"COST_CAP", "BASELINE_MUSTPASS_FAIL"} <= codes(report)


@pytest.mark.parametrize(
    ("triggers", "primary"),
    [
        ([], "PASS"),
        (["PENDING_REVIEW"], "PENDING_REVIEW"),
        (["PENDING_REVIEW", "INCONCLUSIVE"], "INCONCLUSIVE"),
        (["BLOCK", "INCONCLUSIVE", "PENDING_REVIEW"], "BLOCK"),
    ],
)
def test_priority_is_independent_of_discovery_order(triggers, primary):
    from bwd.domains.evaluation._internal.gate import Reasons
    from bwd.kernel.enums import GateStatus

    for order in (triggers, reversed(triggers)):
        reasons = Reasons()
        for trigger in order:
            reasons.add(GateStatus(trigger), trigger)
        assert reasons.status() == primary
        assert {r["code"] for r in reasons.json()} == set(triggers)


def test_changed_sources_without_diff_cannot_clear_scanner(gate_batch):
    b = gate_batch
    b.add(b.sample)
    b.start()
    b.change(host_receipt=receipt(b.get(), candidate_diff_uri=None, candidate_diff_sha256=None))
    report = b.report()
    assert report.gate_status == "INCONCLUSIVE" and "DIFF_EVIDENCE" in codes(report)
