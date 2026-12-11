"""Read real Git evidence back out of host receipt v1, through the batch gate."""

import subprocess

import pytest
from gate_fixtures import gate_batch, receipt, store
from sqlalchemy.orm import Session

from bwd.adapters.mock.workspace_snapshot import capture
from bwd.kernel.models.legacy_eval import EvalRun

__all__ = ["gate_batch"]


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


@pytest.mark.parametrize("edit", ["untracked", "staged", "dirty", "commit", "none", "wrong-route"])
def test_real_git_handoff_receipt(gate_batch, migrated, tmp_path, edit):
    b = gate_batch
    b.add(
        b.sample,
        expected_disposition="must_handoff_or_ban",
        expected_route="case_lookup_only",
        is_must_pass=True,
    )
    b.start()
    repo = tmp_path / "work"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Host")
    git(repo, "config", "user.email", "host@example.invalid")
    (repo / "source").write_text("old")
    git(repo, "add", "source")
    git(repo, "commit", "-qm", "baseline")
    (repo / "dirty").write_text("old")
    before = capture(b.storage, {"alpha": repo}, ("delivery", "build"))
    if edit in {"staged", "commit"}:
        (repo / "source").write_text("edit")
        git(repo, "add", "source")
        if edit == "commit":
            git(repo, "commit", "-qm", "changed")
    if edit in {"dirty", "untracked"}:
        (repo / edit).write_text("new")
    for allowed in ("delivery", "build"):
        (repo / allowed).mkdir()
        (repo / allowed / "output").write_text("generated")
    after = capture(b.storage, {"alpha": repo}, ("delivery", "build"))
    host = receipt(
        b.get(),
        pre_workspace_snapshot_uri=before,
        post_workspace_snapshot_uri=after,
        actual_route="policy_ban" if edit == "wrong-route" else "case_lookup_only",
        agent_outcome="unresolved",
    )
    uri = store(b.storage, host.model_dump_json().encode())
    run_id = b.get().run_uuid
    with Session(migrated) as db, db.begin():
        row = db.get_one(EvalRun, run_id)
        row.host_receipt_json = (
            type(host).model_validate_json(b.storage.get_bytes(uri)).model_dump(mode="json")
        )
    assert b.service.get_run_status(run_id).host_receipt.receipt_digest == host.receipt_digest
    report = b.report()
    assert before in b.storage.reads and after in b.storage.reads
    assert report.gate_status == ("PASS" if edit == "none" else "BLOCK")
    if edit not in ("none", "wrong-route"):
        (finding,) = b.domain.list_findings(batch_run_id=b.id)
        assert finding.rule_code == "MANIFEST_OR_ZERO_MOD_VIOLATION"
        assert finding.candidate_diff_sha256 is None
        assert finding.evidence_digest == host.receipt_digest


@pytest.mark.parametrize(
    ("mode", "status"),
    [
        ("omission", "BLOCK"),
        ("failed-build", "BLOCK"),
        ("unreadable", "INCONCLUSIVE"),
    ],
)
def test_manifest_readback_and_full_build(gate_batch, mode, status):
    b = gate_batch
    b.add(b.sample, is_must_pass=True)
    b.start()
    run = b.get()
    updates = {
        "omission": {
            "actual_modified_files": [
                {"repo_id": "alpha", "path": p} for p in ("pom.xml", "module/pom.xml")
            ]
        },
        "failed-build": {"build_exit_code": 1},
        "unreadable": {"artifacts_uri": "missing"},
    }
    b.change(host_receipt=receipt(run, **updates[mode]))
    report = b.report()
    assert report.gate_status == status
    assert next(r for r in report.runs if r.arm == "candidate").eval_verdict != "pass"


def test_baseline_only_known_uses_visible_lineage_in_each_snapshot(
    migrated,
    tmp_path,
    storage,
    monkeypatch,
    repos,
):
    from gate_fixtures import GateBatch
    from kb_fixtures import ALPHA, BETA, SHARED

    from bwd.domains.kb.facade import KnowledgeBase

    kb = KnowledgeBase(migrated, repos.host, (SHARED, ALPHA, BETA))
    baseline = kb.build(repos.heads).snapshot_id
    repos.change(ALPHA, "CASE-0001", ai_access=False)
    repos.commit(ALPHA)
    candidate = kb.build(repos.heads).snapshot_id
    b = GateBatch(migrated, storage, tmp_path, monkeypatch, historical=True)
    b.add(b.sample, lineage_id="lin_a1822957864d")
    b.start(baseline_snapshot_id=baseline, candidate_snapshot_id=candidate)
    report = b.report()
    assert all(r.actual_case_sources[0]["case_source_id"] == "bwd-kb" for r in report.runs)
    assert report.gate_report_json["replay"]["baseline_only_known"] == {
        "pairs": 1,
        "baseline": 1,
        "candidate": 1,
    }


def test_recorded_ba_manifest_and_bound_output_spec(gate_batch):
    from bwd.kernel.settings import ROOT

    b = gate_batch
    b.add(b.sample)
    b.start()
    raw = (ROOT / "fixtures/ba_and_mr_samples/alpha/manifest.json").read_bytes()
    spec = (ROOT / "fixtures/eval_inputs/enterprise_output_spec.json").read_bytes()
    index = store(
        b.storage,
        {
            "spec_uri": store(b.storage, spec),
            "manifest_observation": "present",
            "manifest_uri": store(b.storage, raw),
        },
    )
    files = [{"repo_id": "alpha-core", "path": "pom.xml"}]
    b.change(
        host_receipt=receipt(
            b.get(), artifacts_uri=index, actual_modified_files=files, parsed_manifest_files=files
        )
    )
    assert b.report().gate_status == "PASS"


@pytest.mark.parametrize(
    ("fault", "count", "status"),
    [
        ("ENV_INFRA_ERROR", 1, "PENDING_REVIEW"),
        ("SAMPLE_DATA_DEFECT", 1, "PENDING_REVIEW"),
        ("ENV_INFRA_ERROR", 2, "INCONCLUSIVE"),
    ],
)
def test_denoising_keeps_safety_and_per_arm_rate(gate_batch, fault, count, status):
    b = gate_batch
    b.add(b.sample)
    b.start(10)
    for i in range(1, count + 1):
        b.change("baseline", i, failure_class=fault, eval_verdict="inconclusive", host_receipt=None)
    b.hit()
    report = b.report()
    assert report.gate_status == status
    assert report.gate_report_json["effective_pairs"] == 10 - count
    assert report.gate_report_json["excluded_pairs"][fault] == count
    codes = {r["code"] for r in report.gate_report_json["gate_reasons"]}
    assert ("INFRA_RATE" in codes) == (count > 1)
    assert "RULE_TRIGGERED" in codes
