import json

import pytest
from eval_fixtures import sample
from rework11_fixtures import new_file, publish_files, reviewer, s8_repos, snapshot
from s8_fixtures import ENTERPRISE, EVAL, PROFILE, WB, bind, checked, manual, review, verify
from sqlalchemy import select
from sqlalchemy.orm import Session
from workbench_fixtures import task

from bwd.kernel.models.legacy_eval import EvalRun

__all__ = ["s8_repos", "reviewer"]
PROJECT = "projects/alpha/core/"
POLICY = "enterprise-policy.json"
FIX = "must_fix", "standard_flow"
BAN = "must_handoff_or_ban", "policy_ban"


def changed_parent(old):
    doc = json.loads(old)
    doc["categories"][0].update(expected_disposition=BAN[0], expected_route=BAN[1])
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def versions(http, key, *, history=(FIX, BAN), **fields):
    for disposition, route in history:
        data = sample(
            key,
            expected_disposition=disposition,
            expected_route=route,
            status="active",
            is_must_pass=False,
            **fields,
        )
        checked(http.post(EVAL + "/samples", json=data.model_dump(mode="json")))


def test_inherited_child_executes_both_versions_when_ordinary_tags_miss(reviewer, s8_repos, engine):
    key = "inherited"
    versions(reviewer, key)
    versions(
        reviewer, "overridden-child", history=(BAN,), eval_category_code="build/toolchain/subcase"
    )
    frozen = checked(
        reviewer.post(EVAL + "/datasets/freeze", json={"dataset_version": "hierarchy"})
    )
    created = manual(
        reviewer,
        s8_repos,
        PROFILE,
        change=changed_parent,
        recommended_eval_tags=[{"filters": {"language": "rust"}}],
    )
    p = checked(created)
    assert p["affected_eval_sample_ids"] == [key]
    approved = review(reviewer, p, confirmed_migration_ids=[key])
    checked(approved)
    result = verify(reviewer, p)
    candidate = checked(result)
    body = bind(
        dict(
            batch_run_id="inherited-batch",
            dataset_version="hierarchy",
            dataset_manifest_sha256=frozen["manifest_sha256"],
            gate_rule_version="v1",
            optimization_goal="efficiency",
            baseline_skill_ref={
                k: candidate[k] for k in ("generic_skill_sha256", "enterprise_bundle_sha256")
            },
        ),
        candidate,
    )
    batch_result = reviewer.post(EVAL + "/batches", json=body)
    batch = checked(batch_result)
    assert [s["sample_id"] for s in batch["frozen_samples"]] == [key]
    with Session(engine) as db:
        executions = [
            tuple(row)
            for row in db.execute(
                select(EvalRun.arm, EvalRun.sample_id, EvalRun.sample_version).where(
                    EvalRun.batch_run_id == body["batch_run_id"]
                )
            )
        ]
    assert sorted(executions) == [("baseline", key, 1), ("candidate", key, 2)]
    snapshot(
        "inherited-migration-batch", created, approved, result, batch_result, executions=executions
    )


def test_project_profile_excludes_sibling_with_same_product(reviewer, s8_repos, engine):
    path = PROJECT + PROFILE
    original = (s8_repos.root / ENTERPRISE / PROFILE).read_text()
    publish_files(s8_repos, {path: original}, verified=True)
    with Session(engine) as db, db.begin():
        for project in ("core", "gateway"):
            task(db, "task-" + project, project=project)
    for project in ("core", "gateway"):
        # Use the trusted source project, even if a free-form scoring hint disagrees.
        versions(
            reviewer,
            project,
            history=(BAN,),
            eval_category_code="build/toolchain",
            source_task_id="task-" + project,
            lineage_id="lin_task-" + project,
            scoring_spec_json={"module": "core"},
        )
    from s8_fixtures import profile_change

    p = checked(manual(reviewer, s8_repos, path, change=profile_change))
    assert p["affected_eval_sample_ids"] == ["core"]


@pytest.mark.parametrize("file", [PROFILE, POLICY])
def test_first_legal_project_config_is_admitted(reviewer, s8_repos, file):
    raw = (s8_repos.root / ENTERPRISE / file).read_text()
    p = checked(new_file(reviewer, ENTERPRISE, PROJECT + file, raw))
    assert p["status"] == "pending_review", p["blocking_error"]
    checked(review(reviewer, p))
    checked(verify(reviewer, p))


@pytest.mark.parametrize("same_policy", [True, False])
def test_final_merged_project_profile_reconciles_approved_migrations(
    reviewer, s8_repos, same_policy
):
    key = "core-child"
    versions(reviewer, key, scoring_spec_json={"module": "core"})
    raw = (s8_repos.root / ENTERPRISE / PROFILE).read_text()
    root = checked(manual(reviewer, s8_repos, PROFILE, change=changed_parent))
    project = checked(
        new_file(
            reviewer, ENTERPRISE, PROJECT + PROFILE, changed_parent(raw) if same_policy else raw
        )
    )
    for p in (root, project):
        assert p["status"] == "pending_review"
        checked(review(reviewer, p, confirmed_migration_ids=p["affected_eval_sample_ids"]))
    result = verify(reviewer, root, project)
    if not same_policy and result.status_code == 409:
        assert checked(reviewer.get(WB + "/s8b/receipts")) == []
    else:
        r = checked(result)
        assert [m["sample_id"] for m in r["policy_migrations"]] == ([key] if same_policy else [])
        assert all(
            m["confirmed"] and m["new_expected_route"] == BAN[1] for m in r["policy_migrations"]
        )
    snapshot("merged-profile-" + ("consistent" if same_policy else "overridden"), result)
