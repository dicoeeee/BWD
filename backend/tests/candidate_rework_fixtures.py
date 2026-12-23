"""Shared synthetic candidate, genuine S8 receipts and controllable host outcomes."""

import pytest
from eval_fixtures import sample
from plugin_evaluation_fixture import UNIT_ONLY, execute
from rework11_fixtures import reviewer, s8_repos
from s8_fixtures import EVAL, GENERIC, NOTE, bind, checked, manual, review, verify
from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.adapters.mock.eval_service_mock import EvalServiceMock
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.models import Skill
from bwd.kernel.models.legacy_eval import EvalRun
from bwd.kernel.settings import ROOT
from bwd.ports.eval_service import HostVerificationReceipt

__all__ = ["reviewer", "s8_repos"]
SAMPLE = "legacy-plugin-integration-tests"
SKILL = "ci-self-healing"


@pytest.fixture
def evaluated(reviewer, s8_repos, engine, monkeypatch):
    baseline_digest = compute_tree_digest(ROOT / "fixtures/mini_skill_repo", packaged=True)
    monkeypatch.setattr(EvalServiceMock, "package_durations", {baseline_digest: 3600})
    with Session(engine) as db, db.begin():
        db.get_one(Skill, SKILL).supported_entry_scenarios = ["mr_pipeline"]
    http = reviewer
    item = sample(SAMPLE, status="active")
    checked(http.post(EVAL + "/samples", json=item.model_dump(mode="json")))
    control = sample("integration-control", status="active", is_must_pass=False)
    checked(http.post(EVAL + "/samples", json=control.model_dump(mode="json")))
    ds = checked(http.post(EVAL + "/datasets/freeze", json={"dataset_version": "rework-20"}))
    a = checked(
        manual(
            http,
            s8_repos,
            NOTE,
            repo=GENERIC,
            revision_reason="修正插件的集成测试规则",
            change=lambda text: text.rstrip() + "\n" + UNIT_ONLY + "\n",
        )
    )
    b = checked(manual(http, s8_repos, revision_reason="补充构建日志查询"))
    for p in (a, b):
        checked(review(http, p))
    c = checked(verify(http, a, b))
    req = bind(
        dict(
            batch_run_id="rework-base",
            dataset_version=ds["dataset_version"],
            dataset_manifest_sha256=ds["manifest_sha256"],
            gate_rule_version="v1",
            optimization_goal="efficiency",
            baseline_skill_ref={
                "generic_skill_sha256": compute_tree_digest(
                    ROOT / "fixtures/mini_skill_repo/skills/ci-self-healing", packaged=True
                ),
                "enterprise_bundle_sha256": baseline_digest,
                "skill_download_config": {"skill_version": "demo-1"},
            },
        ),
        c,
    )
    checked(http.post(EVAL + "/batches", json=req))
    return a, b, c, req


def change_run(engine, batch, change):
    with Session(engine) as db, db.begin():
        row = db.scalars(
            select(EvalRun).filter_by(batch_run_id=batch, arm="candidate", sample_id=SAMPLE)
        ).one()
        if change == "missing":
            row.host_receipt_json = None
            row.host_receipt_version = None
        else:
            from bwd.apps import bootstrap
            from bwd.kernel.models import EvalBatchManifest, S8CheckReceipt
            from bwd.kernel.settings import Settings

            git = bootstrap.build_kb_git(Settings())
            c = db.get_one(
                S8CheckReceipt, db.get_one(EvalBatchManifest, batch).s8b_receipt_id
            ).check_summary_json
            with git.open_worktree(c["candidate_repo"], c["candidate_commit"]) as checkout:
                measured = execute(
                    (checkout / c["package_root"] / "references/notes.md").read_text()
                )
            assert (measured["unit_test_count"], measured["build_exit_code"]) == (
                (2, 0) if change == "fixed" else (1, 1)
            )
            payload = dict(row.host_receipt_json)
            payload.pop("receipt_digest")
            row.host_receipt_json = HostVerificationReceipt.model_validate(
                payload | measured
            ).model_dump(mode="json")
        return row.run_uuid
