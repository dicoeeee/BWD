"""Ticket 11b E2E acceptance tests #2.5 and #2.6: full multi-skill sign-off chain."""

import json

from chain_helpers import (
    LOCAL,
    configure_two_skills,
    fail_candidate_host_receipts,
    freeze_shared_dataset,
    mark_baseline_slower,
    publish_repo_task,
    verify_tag_non_mr_behavior,
)
from skill_fixtures import DEFAULT
from skill_http_helpers import (
    ENTRY_BASE,
    EVAL,
    MR,
    SKILLS,
    checked,
    exchange,
    make_skill_repo,
    manual,
    review,
    standard_body,
    trial_count,
    verify,
)
from sqlalchemy.orm import Session

from bwd.apps.bootstrap import build_storage
from bwd.domains.collector.facade import Collector
from bwd.domains.workbench._internal import s8_checks
from bwd.kernel.models.collector import HealingTask
from bwd.kernel.settings import Settings


def test_multi_skill_e2e_signoff_chain_and_tag_execution(
    client_factory, engine, s8_repos, ba, host, monkeypatch, evidence
):
    """Acceptance #2.5 & #2.6: 2 S8b receipts on 1 frozen dataset, rebinding, 409, Tag run."""
    assert not hasattr(s8_checks, "_bare_mr_guard")
    assert not hasattr(s8_checks, "_SHELL_TOKEN")

    repo_b = "local_multi_repo"
    skill_dir, eval_dir, sealed = "packages/local", "offline/local", "evidence/frozen"
    script = skill_dir + "/scripts/entry"
    make_skill_repo(
        s8_repos,
        repo_b,
        skill_dir=skill_dir,
        eval_dir=eval_dir,
        sealed_path=sealed,
        entry_script=script,
        run_local_in_isolation=True,
    )
    monkeypatch.setenv("BWD_SKILL_REPO_IDS", json.dumps([repo_b]))

    with client_factory() as http:
        # 1. Configure Skill A (layered MR) and Skill B (standalone multi-entry).
        bind_a_switch, reg_b = configure_two_skills(http, repo_b, skill_dir, eval_dir, sealed)

        # 2. Ingest old_task on switch-repo before rebinding (must route to Skill A).
        collector = Collector(engine, ba, build_storage(Settings()), host)
        base_bundle = ba.get_task_bundle("demo-alpha")
        publish_repo_task(ba, base_bundle, "switch-old", "switch-repo", shift_hours=10)
        collector.sync_ba()
        old_before = http.get("/api/v1/audit/tasks/switch-old")
        assert checked(old_before)["task"]["skill_id"] == DEFAULT
        with Session(engine) as db:
            old_pin = db.get_one(HealingTask, "switch-old").binding_snapshot_ref
            assert old_pin

        # 3. Freeze one shared dataset covering both Skills' tiers and declared entries.
        freeze_resp, dataset = freeze_shared_dataset(http)

        # 4. Generate real S8b receipts for Skill A (layered) and Skill B (standalone multi-entry).
        prop_a = checked(manual(http, s8_repos, skill_id=DEFAULT))
        checked(review(http, prop_a))
        s8b_a = verify(http, prop_a)
        receipt_a = checked(s8b_a)
        assert receipt_a["skill_id"] == DEFAULT and receipt_a["package_root"] == "bundle"

        safe_local = ENTRY_BASE.replace(
            "# Local validation", 'echo "diagnostic: ${CI_MERGE_REQUEST_IID:-none}"'
        )
        prop_b = checked(
            manual(
                http,
                s8_repos,
                script,
                repo=repo_b,
                skill_id="local-multi",
                change=lambda _: safe_local,
            )
        )
        assert prop_b["status"] == "pending_review", prop_b["blocking_error"]
        checked(review(http, prop_b))
        s8b_b = verify(http, prop_b)
        receipt_b = checked(s8b_b)
        assert (receipt_b["skill_id"], receipt_b["candidate_repo"], receipt_b["package_root"]) == (
            "local-multi",
            repo_b,
            skill_dir,
        )

        # 5. Submit real standard HTTP batches for BOTH Skills against the SAME frozen dataset.
        body_a = standard_body(dataset, receipt_a, "e2e-batch-a", skill_id=DEFAULT)
        submit_a = http.post(EVAL + "/batches", json=body_a)
        assert submit_a.status_code == 200, submit_a.text
        mark_baseline_slower(engine, "e2e-batch-a")
        detail_a_before = http.get(EVAL + "/batches/e2e-batch-a")
        a_before = checked(detail_a_before)
        assert a_before["gate_status"] == "PASS", a_before["gate_report_json"]
        assert {s["sample_id"] for s in a_before["frozen_samples"]} == {"gen-mr-p0", "alpha-mr-p0"}
        assert all(
            r["actual_enterprise_bundle_sha256"] == receipt_a["enterprise_bundle_sha256"]
            for r in a_before["runs"]
            if r["arm"] == "candidate"
        )

        body_b = standard_body(dataset, receipt_b, "e2e-batch-b", skill_id="local-multi")
        submit_b = http.post(EVAL + "/batches", json=body_b)
        assert submit_b.status_code == 200, submit_b.text
        mark_baseline_slower(engine, "e2e-batch-b")
        detail_b_before = http.get(EVAL + "/batches/e2e-batch-b")
        b_before = checked(detail_b_before)
        assert b_before["gate_status"] == "PASS", b_before["gate_report_json"]
        assert {s["sample_id"] for s in b_before["frozen_samples"]} == {
            "gen-mr-p0",
            "gen-local-p0",
            "beta-mr-p0",
            "beta-local-p1",
        }
        assert all(
            r["actual_enterprise_bundle_sha256"] == receipt_b["enterprise_bundle_sha256"]
            for r in b_before["runs"]
            if r["arm"] == "candidate"
        )
        entry_counts = b_before["gate_report_json"]["tier_breakdown"]["entry_pass_counts"]
        assert entry_counts[MR] >= 1 and entry_counts[LOCAL] >= 1

        # 6. Cross-Skill S8b receipt rejection: 409 and 0 trials.
        cross_a_to_b = http.post(
            EVAL + "/batches",
            json=standard_body(dataset, receipt_a, "cross-a-to-b", skill_id="local-multi"),
        )
        cross_b_to_a = http.post(
            EVAL + "/batches",
            json=standard_body(dataset, receipt_b, "cross-b-to-a", skill_id=DEFAULT),
        )
        assert cross_a_to_b.status_code == 409 and trial_count(engine, "cross-a-to-b") == 0
        assert cross_b_to_a.status_code == 409 and trial_count(engine, "cross-b-to-a") == 0

        # 7. Repo re-binding: new tasks follow new binding; old task & frozen batches immutable.
        deactivate = http.patch(
            f"{SKILLS}/{DEFAULT}/bindings/" + bind_a_switch["binding_id"],
            json={"status": "inactive"},
        )
        assert deactivate.status_code == 200
        rebind = http.post(
            f"{SKILLS}/local-multi/bindings",
            json=dict(
                entry_scenario=MR,
                scope_level="repo",
                product_id="alpha",
                project_id="core",
                repo_id="switch-repo",
            ),
        )
        assert rebind.status_code == 200
        resolved = http.get(
            f"{SKILLS}/resolve",
            params=dict(
                entry_scenario=MR, product_id="alpha", project_id="core", repo_id="switch-repo"
            ),
        )
        assert checked(resolved)["skill_id"] == "local-multi"

        publish_repo_task(ba, base_bundle, "switch-new", "switch-repo", shift_hours=20)
        publish_repo_task(ba, base_bundle, "switch-old", "switch-repo", shift_hours=24)
        collector.sync_ba()
        new_after = http.get("/api/v1/audit/tasks/switch-new")
        old_after = http.get("/api/v1/audit/tasks/switch-old")
        assert checked(new_after)["task"]["skill_id"] == "local-multi"
        assert checked(old_after)["task"]["skill_id"] == DEFAULT
        with Session(engine) as db:
            assert db.get_one(HealingTask, "switch-old").binding_snapshot_ref == old_pin

        detail_a_after = http.get(EVAL + "/batches/e2e-batch-a")
        detail_b_after = http.get(EVAL + "/batches/e2e-batch-b")
        a_after, b_after = checked(detail_a_after), checked(detail_b_after)
        immutable_fields = (
            "frozen_samples",
            "selection_policy_json",
            "gate_status",
            "gate_report_json",
        )
        for before, after in [(a_before, a_after), (b_before, b_after)]:
            for key in immutable_fields:
                assert before[key] == after[key]

        # 8. Missing host-verified passing evidence for a declared entry blocks PASS.
        missing_submit = http.post(
            EVAL + "/batches",
            json=standard_body(dataset, receipt_b, "e2e-missing-entry", skill_id="local-multi"),
        )
        assert missing_submit.status_code == 200, missing_submit.text
        mark_baseline_slower(engine, "e2e-missing-entry")
        assert checked(http.get(EVAL + "/batches/e2e-missing-entry"))["gate_status"] == "PASS"
        fail_candidate_host_receipts(engine, "e2e-missing-entry", ["gen-local-p0", "beta-local-p1"])
        missing_detail = http.get(EVAL + "/batches/e2e-missing-entry")
        missing = checked(missing_detail)
        missing_report = missing["gate_report_json"]
        assert missing["gate_status"] == "BLOCK"
        assert missing_report["tier_breakdown"]["entry_pass_counts"][LOCAL] == 0
        assert missing_report["tier_breakdown"]["entry_pass_counts"][MR] >= 1
        assert LOCAL in missing_report["uncovered_slices"]
        assert any(r["code"] == "NO_PASSING_ENTRY" for r in missing_report["gate_reasons"])

        # 9. Final candidate Tag clean non-MR execution (positive + hygiene & merged negative).
        tag_exec = verify_tag_non_mr_behavior(
            http, engine, s8_repos, repo_b, script, receipt_b["candidate_tag"]
        )

        evidence(
            "multi-skill-isolation",
            dict(
                register_skill_b=exchange(reg_b),
                freeze_shared_dataset=exchange(freeze_resp),
                s8b_receipt_a=exchange(s8b_a),
                s8b_receipt_b=exchange(s8b_b),
                batch_a=dict(submit=exchange(submit_a), detail=exchange(detail_a_before)),
                batch_b=dict(submit=exchange(submit_b), detail=exchange(detail_b_before)),
                cross_skill_409=dict(
                    a_receipt_on_b=dict(
                        http=exchange(cross_a_to_b), trials=trial_count(engine, "cross-a-to-b")
                    ),
                    b_receipt_on_a=dict(
                        http=exchange(cross_b_to_a), trials=trial_count(engine, "cross-b-to-a")
                    ),
                ),
                repo_rebind=dict(
                    deactivate_old=exchange(deactivate),
                    bind_new=exchange(rebind),
                    resolve_after=exchange(resolved),
                    old_task_before=exchange(old_before),
                    old_task_after=exchange(old_after),
                    new_task_after=exchange(new_after),
                    batch_a_immutable=a_before["gate_report_json"] == a_after["gate_report_json"],
                    batch_b_immutable=b_before["gate_report_json"] == b_after["gate_report_json"],
                ),
                missing_host_entry_block=exchange(missing_detail),
                final_tag_non_mr_execution=tag_exec,
            ),
        )
