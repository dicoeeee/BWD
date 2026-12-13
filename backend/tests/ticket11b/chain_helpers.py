"""Focused setup and verification helpers for the 11b multi-skill E2E sign-off chain."""

import subprocess
from datetime import timedelta

from skill_fixtures import DEFAULT
from skill_http_helpers import (
    ENTRY_BASE,
    EVAL,
    MR,
    SKILLS,
    add_sample,
    checked,
    exchange,
    manual,
    review,
    verify,
)
from sqlalchemy import text
from sqlalchemy.orm import Session

from bwd.kernel.dtos import HostVerificationReceipt
from bwd.kernel.enums import EntryScenario
from bwd.kernel.models.legacy_eval import EvalRun

LOCAL = "local_compile"


def publish_repo_task(ba, base_bundle, task_id: str, repo_id: str, shift_hours: int) -> None:
    updated = base_bundle.task.ba_updated_at + timedelta(days=30, hours=shift_hours)
    task = base_bundle.task.model_copy(
        update=dict(
            healing_task_id=task_id,
            ba_source_id="ba-" + task_id,
            product_id="alpha",
            project_id="core",
            repo_id=repo_id,
            mr_iid="900",
            mr_ref=f"{repo_id}!900",
            entry_scenario=EntryScenario.MR_PIPELINE,
            ba_updated_at=updated,
        )
    )
    rounds = tuple(
        r.model_copy(
            update=dict(
                invocation_id=f"{task_id}-r{r.round_no}",
                outer_verify_run_id=f"{task_id}-outer-{r.round_no}",
            )
        )
        for r in base_bundle.rounds
    )
    ba.publish(base_bundle.model_copy(update=dict(task=task, rounds=rounds, skill_id=None)))


def configure_two_skills(http, repo_b: str, skill_dir: str, eval_dir: str, sealed: str):
    for b in checked(http.get(f"{SKILLS}/{DEFAULT}/bindings")):
        if b["entry_scenario"] != MR:
            checked(
                http.patch(
                    f"{SKILLS}/{DEFAULT}/bindings/" + b["binding_id"],
                    json={"status": "inactive"},
                )
            )
    checked(http.patch(f"{SKILLS}/{DEFAULT}", json={"supported_entry_scenarios": [MR]}))
    bind_a_switch = checked(
        http.post(
            f"{SKILLS}/{DEFAULT}/bindings",
            json=dict(
                entry_scenario=MR,
                scope_level="repo",
                product_id="alpha",
                project_id="core",
                repo_id="switch-repo",
            ),
        )
    )
    reg_b = http.post(
        SKILLS,
        json=dict(
            skill_id="local-multi",
            platform_a_name="local-multi",
            display_name="Multi-Entry Local & MR Skill",
            git_repo_id=repo_b,
            skill_dir=skill_dir,
            eval_dir=eval_dir,
            sealed_evidence_path=sealed,
            enterprise_repo_id=None,
            supported_entry_scenarios=[MR, LOCAL],
        ),
    )
    assert reg_b.status_code == 200, reg_b.text
    checked(
        http.post(
            f"{SKILLS}/local-multi/bindings",
            json=dict(entry_scenario=LOCAL, scope_level="global"),
        )
    )
    checked(
        http.post(
            f"{SKILLS}/local-multi/bindings",
            json=dict(entry_scenario=MR, scope_level="product", product_id="beta"),
        )
    )
    return bind_a_switch, reg_b


def freeze_shared_dataset(http):
    rows = [
        ("gen-mr-p0", "shared", MR, "generic", "p0_must_pass"),
        ("gen-local-p0", "shared", LOCAL, "generic", "p0_must_pass"),
        ("alpha-mr-p0", "alpha", MR, "product", "p0_must_pass"),
        ("beta-mr-p0", "beta", MR, "product", "p0_must_pass"),
        ("beta-local-p1", "beta", LOCAL, "product", "p1_core"),
    ]
    for key, product, entry, tier, grade in rows:
        add_sample(http, key, product=product, entry=entry, tier=tier, grade=grade)
    resp = http.post(EVAL + "/datasets/freeze", json={"dataset_version": "shared-ds-v2"})
    return resp, checked(resp)


def mark_baseline_slower(engine, batch_id: str) -> None:
    """Give baseline higher duration than candidate so efficiency target is cleanly met."""
    with Session(engine) as db, db.begin():
        rows = db.query(EvalRun).filter_by(batch_run_id=batch_id, arm="baseline").all()
        assert rows
        for row in rows:
            row.duration_sec = (row.duration_sec or 120) * 2


def fail_candidate_host_receipts(engine, batch_id: str, sample_ids: list[str]) -> None:
    with Session(engine) as db, db.begin():
        rows = (
            db.query(EvalRun)
            .filter(
                EvalRun.batch_run_id == batch_id,
                EvalRun.arm == "candidate",
                EvalRun.sample_id.in_(sample_ids),
            )
            .all()
        )
        assert rows
        for row in rows:
            proof = dict(row.host_receipt_json, build_exit_code=2)
            proof.pop("receipt_digest")
            row.host_receipt_json = HostVerificationReceipt.model_validate(proof).model_dump(
                mode="json"
            )


def verify_tag_non_mr_behavior(http, engine, s8_repos, repo_b: str, script: str, tag: str) -> dict:
    with s8_repos.host.open_worktree(repo_b, "refs/tags/" + tag) as tree:
        ok_run = subprocess.run(
            ["/bin/sh", script, LOCAL],
            cwd=tree,
            env={"PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    assert ok_run.returncode == 0, ok_run.stderr
    assert "diagnostic: none" in ok_run.stdout

    hygiene_resp = manual(
        http,
        s8_repos,
        script,
        repo=repo_b,
        skill_id="local-multi",
        change=lambda _: '#!/bin/sh\necho "$CI_MERGE_REQUEST_IID"\n',
    )
    assert checked(hygiene_resp)["status"] == "s8a_blocked"

    p1 = checked(
        manual(
            http,
            s8_repos,
            script,
            repo=repo_b,
            skill_id="local-multi",
            change=lambda s: s.replace("# Local validation", "set -e"),
        )
    )
    p2 = checked(
        manual(
            http,
            s8_repos,
            script,
            repo=repo_b,
            skill_id="local-multi",
            change=lambda s: s.replace("# Additional checks", 'test "$1" = mr_pipeline'),
        )
    )
    assert p1["status"] == "pending_review" and p2["status"] == "pending_review"
    checked(review(http, p1))
    checked(review(http, p2))
    broken_s8b = verify(http, p1, p2)
    assert broken_s8b.status_code == 409 and "isolation:" in broken_s8b.text

    broken_script = ENTRY_BASE.replace("# Local validation", "set -e").replace(
        "# Additional checks", 'test "$1" = mr_pipeline'
    )
    bad_run = subprocess.run(
        ["/bin/sh", "-c", broken_script, "--", LOCAL],
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert bad_run.returncode != 0
    with engine.connect() as db:
        passed_s8b = db.scalar(
            text(
                "SELECT count(*) FROM s8_check_receipts "
                "WHERE skill_id='local-multi' AND stage='s8b' AND blocking_error IS NULL"
            )
        )
    assert passed_s8b == 1
    return dict(
        candidate_tag=tag,
        positive=dict(
            command=["/bin/sh", script, LOCAL],
            exit_code=ok_run.returncode,
            stdout=ok_run.stdout,
        ),
        multi_entry_hygiene_s8a_blocked=exchange(hygiene_resp),
        broken_merged_s8b_409=exchange(broken_s8b),
        broken_merged_non_mr_run=dict(exit_code=bad_run.returncode, stderr=bad_run.stderr),
    )
