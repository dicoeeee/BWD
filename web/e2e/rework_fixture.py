"""Create named, isolated rework examples through the normal local APIs.

The only simulated signals are the host receipts for these named demo trials.
All gates, approvals, candidate tags, rollbacks and retries use BWD services.
"""

import difflib
from fastapi.testclient import TestClient
from plugin_evaluation_fixture import UNIT_ONLY, execute
from sqlalchemy import select
from sqlalchemy.orm import Session
from bwd.apps import bootstrap
from bwd.apps.api.main import create_app
from bwd.kernel.db import create_db_engine
from bwd.kernel.dtos import HostVerificationReceipt
from bwd.kernel.models import EvalBatchManifest, ImprovementProposal
from bwd.kernel.models.legacy_eval import EvalRun
from bwd.kernel.settings import Settings

SKILL = "ci-self-healing-local"
WB = "/api/v1/workbench"
EVAL = "/api/v1/eval"
TITLE = "构建插件的集成测试规则"


def ok(resp):
    resp.raise_for_status()
    return resp.json()


def prepare(settings, cases=("block", "missing", "concurrent")):
    if (
        settings.adapter_mode != "mock"
        or settings.adapter_modes["eval_service"] != "mock"
    ):
        raise ValueError("Synthetic examples require the local mock services")
    settings.local_database()
    engine = create_db_engine(settings)
    try:
        with Session(engine) as db:
            source = db.get_one(EvalBatchManifest, "demo-gate-11b")
            owner = db.get_one(ImprovementProposal, "demo-11b-local-handoff")
            if source.skill_id != SKILL or owner.skill_id != SKILL:
                raise ValueError("Missing synthetic multi-Skill fixtures")
            profile = dict(
                target_repo=owner.recommended_eval_tags["target_repo"],
                base_version=owner.recommended_eval_tags["base_version"],
                target_files=owner.target_files,
                git_diff_text=owner.git_diff_text,
            )
            template = {
                k: getattr(source, k)
                for k in (
                    "dataset_version",
                    "dataset_manifest_sha256",
                    "baseline_snapshot_id",
                    "baseline_skill_ref",
                    "gate_rule_version",
                    "optimization_goal",
                )
            }
            template["rules"] = source.tag_query_rules
        git = bootstrap.build_kb_git(settings)
        target = "case-source.md"
        original = git.read_tree(profile["target_repo"], profile["base_version"])[
            target
        ].content.decode()
        changed = original.rstrip() + "\n\n" + UNIT_ONLY + "\n"
        patch = "".join(
            difflib.unified_diff(
                original.splitlines(True),
                changed.splitlines(True),
                "a/" + target,
                "b/" + target,
            )
        )
        result = {}
        with TestClient(
            create_app(settings), headers={"x-bwd-user": "reviewer"}
        ) as http:
            for case in cases:
                batch_id = "demo-20-plugin-" + case
                result[case] = batch_id
                with Session(engine) as db:
                    existing = db.get(EvalBatchManifest, batch_id)
                    if existing:
                        if existing.skill_id != SKILL or not existing.s8b_receipt_id:
                            raise ValueError("Example ID already occupied")
                        continue
                props = []
                for title, body in [
                    (
                        TITLE,
                        dict(
                            target_repo=profile["target_repo"],
                            base_version=profile["base_version"],
                            target_files=[target],
                            git_diff_text=patch,
                        ),
                    ),
                    ("工具链异常按原策略转交", profile),
                ]:
                    p = ok(
                        http.post(
                            WB + "/proposals",
                            json=body
                            | dict(
                                skill_id=SKILL,
                                week_key="2026-W48",
                                revision_reason=title + " · " + case,
                                change_rationale="合成构建验证样例。",
                            ),
                        )
                    )
                    rev = dict(
                        skill_id=SKILL,
                        action="approve",
                        expected_revision=p["revision"],
                        expected_diff_sha256=p["diff_sha256"],
                        expected_s8a_receipt_id=p["s8a_receipt_id"],
                        confirmed_clause_ids=[
                            i["behavior_id"] for i in p["spec_review_items"] or []
                        ],
                        confirmed_migration_ids=[
                            m["sample_id"] for m in p["policy_migrations"]
                        ],
                    )
                    ok(
                        http.post(
                            WB + "/proposals/" + p["proposal_id"] + "/review", json=rev
                        )
                    )
                    props.append(p["proposal_id"])
                candidate = ok(
                    http.post(
                        WB + "/s8b/verify",
                        json={"skill_id": SKILL, "proposal_ids": props},
                    )
                )
                report = ok(
                    http.post(
                        EVAL + "/batches",
                        json=template
                        | dict(
                            batch_run_id=batch_id,
                            skill_id=SKILL,
                            s8b_receipt_id=candidate["receipt_id"],
                            candidate_skill_ref={
                                k: candidate[k]
                                for k in (
                                    "generic_skill_sha256",
                                    "enterprise_bundle_sha256",
                                )
                            },
                        ),
                    )
                )
                if report["gate_status"] != "PASS":
                    raise ValueError((case, report["gate_report_json"]["gate_reasons"]))
                # Select a real P0 in this candidate that expects a build, avoiding the deliberately migrated handoff.
                with Session(engine) as db, db.begin():
                    pool = {
                        f["sample_id"]
                        for f in report["frozen_samples"]
                        if f["is_must_pass"] and not f["is_policy_migrated"]
                    }
                    trial = next(
                        x
                        for x in db.scalars(
                            select(EvalRun)
                            .where(
                                EvalRun.batch_run_id == batch_id,
                                EvalRun.arm == "candidate",
                                EvalRun.sample_id.in_(pool),
                            )
                            .order_by(EvalRun.sample_id, EvalRun.repeat_idx)
                        )
                        if x.host_receipt_json
                        and x.host_receipt_json.get("build_exit_code") == 0
                        and x.host_receipt_json.get("actual_route") == "standard_flow"
                    )
                    if case == "missing":
                        trial.host_receipt_json = None
                        trial.host_receipt_version = None
                    else:
                        receipt = dict(trial.host_receipt_json)
                        receipt.pop("receipt_digest")
                        with git.open_worktree(
                            candidate["candidate_repo"], candidate["candidate_commit"]
                        ) as checkout:
                            measured = execute(
                                (
                                    checkout
                                    / candidate["package_root"]
                                    / "enterprise"
                                    / target
                                ).read_text()
                            )
                        assert (
                            measured["unit_test_count"] == 1
                            and measured["build_exit_code"] != 0
                        )
                        receipt.update(measured)
                        trial.host_receipt_json = (
                            HostVerificationReceipt.model_validate(receipt).model_dump(
                                mode="json"
                            )
                        )
                actual = ok(http.get(EVAL + "/batches/" + batch_id))
                expected = "INCONCLUSIVE" if case == "missing" else "BLOCK"
                if actual["gate_status"] != expected:
                    raise ValueError(
                        (
                            expected,
                            actual["gate_status"],
                            actual["gate_report_json"]["gate_reasons"],
                        )
                    )
        return result
    finally:
        engine.dispose()
