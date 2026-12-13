"""Ticket 11b E2E acceptance tests #2.2, #2.3, and #2.4 with real HTTP JSON evidence."""

import json

from skill_http_helpers import (
    ENTRY_BASE,
    EVAL,
    MR,
    WB,
    add_sample,
    bind_scope,
    checked,
    exchange,
    make_skill_repo,
    manual,
    review,
    standard_body,
    trial_count,
    verify,
)
from sqlalchemy import text

from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.settings import ROOT


def test_mr_only_skill_passes_s8a_and_s8b(client_factory, s8_repos, monkeypatch, evidence):
    """Acceptance #2.2: single-entry MR Skill with CI_MERGE_REQUEST_IID passes S8a & S8b."""
    repo = "mr_only_repo"
    skill_dir, eval_dir, sealed = "packages/mr-only", "offline/mr-only", "evidence/mr-sealed"
    script = skill_dir + "/scripts/entry"
    make_skill_repo(
        s8_repos,
        repo,
        skill_dir=skill_dir,
        eval_dir=eval_dir,
        sealed_path=sealed,
        entry_script=script,
    )
    monkeypatch.setenv("BWD_SKILL_REPO_IDS", json.dumps([repo]))
    with client_factory() as http:
        reg = http.post(
            "/api/v1/skills",
            json=dict(
                skill_id="mr-only-skill",
                platform_a_name="mr-only-skill",
                display_name="MR-Only Single-Entry Skill",
                git_repo_id=repo,
                skill_dir=skill_dir,
                eval_dir=eval_dir,
                sealed_evidence_path=sealed,
                supported_entry_scenarios=[MR],
            ),
        )
        assert reg.status_code == 200, reg.text
        mr_script = '#!/bin/sh\n# MR-only entry\ntest -n "$CI_MERGE_REQUEST_IID"\nexit 0\n'
        prop_resp = manual(
            http,
            s8_repos,
            script,
            repo=repo,
            skill_id="mr-only-skill",
            change=lambda _: mr_script,
        )
        prop = checked(prop_resp)
        assert prop["status"] == "pending_review", prop["blocking_error"]
        assert prop["blocking_error"] is None and prop["s8a_receipt_id"]
        rev_resp = review(http, prop)
        assert checked(rev_resp)["status"] == "approved"
        s8b_resp = verify(http, prop)
        receipt = checked(s8b_resp)
        assert receipt["skill_id"] == "mr-only-skill"
        assert receipt["candidate_repo"] == repo and receipt["package_root"] == skill_dir
        assert receipt["candidate_tag"].startswith("candidate-")
        assert receipt["generic_skill_sha256"] and receipt["enterprise_bundle_sha256"]
        listed = http.get(WB + "/s8b/receipts", params={"skill_id": "mr-only-skill"})
        assert checked(listed) == [receipt]
        evidence(
            "mr-only-skill-pass",
            dict(
                register=exchange(reg),
                proposal_s8a=exchange(prop_resp),
                review=exchange(rev_resp),
                s8b_verify=exchange(s8b_resp),
                list_receipts=exchange(listed),
            ),
        )


def test_standalone_skill_s8b_and_real_dispatch_digest_readback(
    client_factory, engine, s8_repos, monkeypatch, evidence
):
    """Acceptance #2.3: standalone Skill Tag + real trial dispatch actual digest readback."""
    repo = "standalone_repo"
    skill_dir = "packages/standalone"
    eval_dir = "offline/standalone"
    sealed = "evidence/standalone-sealed"
    script = skill_dir + "/scripts/entry"
    make_skill_repo(
        s8_repos,
        repo,
        skill_dir=skill_dir,
        eval_dir=eval_dir,
        sealed_path=sealed,
        entry_script=script,
    )
    monkeypatch.setenv("BWD_SKILL_REPO_IDS", json.dumps([repo]))
    with client_factory() as http:
        reg = http.post(
            "/api/v1/skills",
            json=dict(
                skill_id="standalone-skill",
                platform_a_name="standalone-skill",
                display_name="Standalone Single-Repo Skill",
                git_repo_id=repo,
                skill_dir=skill_dir,
                eval_dir=eval_dir,
                sealed_evidence_path=sealed,
                enterprise_repo_id=None,
                supported_entry_scenarios=[MR],
            ),
        )
        assert reg.status_code == 200, reg.text
        binding_resp = http.post(
            "/api/v1/skills/standalone-skill/bindings",
            json=dict(entry_scenario=MR, scope_level="product", product_id="beta"),
        )
        assert binding_resp.status_code == 200, binding_resp.text
        updated = ENTRY_BASE.replace("# Local validation", 'echo "standalone-v2"')
        prop_resp = manual(
            http,
            s8_repos,
            script,
            repo=repo,
            skill_id="standalone-skill",
            change=lambda _: updated,
        )
        prop = checked(prop_resp)
        assert prop["status"] == "pending_review", prop["blocking_error"]
        rev_resp = review(http, prop)
        assert checked(rev_resp)["status"] == "approved"
        s8b_resp = verify(http, prop)
        receipt = checked(s8b_resp)
        assert (receipt["candidate_repo"], receipt["package_root"]) == (repo, skill_dir)
        assert receipt["generic_skill_sha256"] and receipt["enterprise_bundle_sha256"]
        tag_ref = "refs/tags/" + receipt["candidate_tag"]
        assert s8_repos.host.resolve_commit(repo, tag_ref) == receipt["candidate_commit"]
        with s8_repos.host.open_worktree(repo, tag_ref) as tree:
            assert not (tree / "bundle").exists()
            assert compute_tree_digest(tree / skill_dir) == receipt["generic_skill_sha256"]
            assert (
                compute_tree_digest(tree / skill_dir, packaged=True)
                == receipt["enterprise_bundle_sha256"]
            )

        add_sample(
            http, "standalone-gen-p0", product="shared", tier="generic", grade="p0_must_pass"
        )
        add_sample(http, "standalone-beta-p0", product="beta", tier="product", grade="p0_must_pass")
        freeze_resp = http.post(
            EVAL + "/datasets/freeze", json={"dataset_version": "standalone-ds-v1"}
        )
        dataset = checked(freeze_resp)
        body = standard_body(dataset, receipt, "standalone-std-1", skill_id="standalone-skill")
        submit_resp = http.post(EVAL + "/batches", json=body)
        batch = checked(submit_resp)
        injected = batch["candidate_skill_ref"]["skill_download_config"]
        assert injected == {
            "candidate_repo": repo,
            "candidate_tag": receipt["candidate_tag"],
            "candidate_commit": receipt["candidate_commit"],
            "package_root": skill_dir,
        }
        detail_resp = http.get(EVAL + "/batches/standalone-std-1")
        detail = checked(detail_resp)
        candidate_runs = [r for r in detail["runs"] if r["arm"] == "candidate"]
        assert len(candidate_runs) == 2
        assert all(
            r["actual_enterprise_bundle_sha256"] == receipt["enterprise_bundle_sha256"]
            and r["eval_verdict"] == "pass"
            for r in candidate_runs
        )
        codes = {r["code"] for r in detail["gate_report_json"]["gate_reasons"]}
        assert codes.isdisjoint(
            {"S8B_EVIDENCE", "UNVERIFIED_ATTEMPT", "MUSTPASS_FAIL", "NO_PASSING_ENTRY"}
        ), codes
        assert detail["gate_report_json"]["tier_breakdown"]["entry_pass_counts"] == {MR: 2}
        run_readback = http.get(EVAL + "/runs/" + candidate_runs[0]["run_uuid"])
        assert (
            checked(run_readback)["actual_enterprise_bundle_sha256"]
            == receipt["enterprise_bundle_sha256"]
        )

        tampered = body | {
            "batch_run_id": "standalone-tampered-root",
            "candidate_skill_ref": body["candidate_skill_ref"]
            | {"skill_download_config": {"package_root": "bundle"}},
        }
        tampered_resp = http.post(EVAL + "/batches", json=tampered)
        assert tampered_resp.status_code == 409
        assert trial_count(engine, "standalone-tampered-root") == 0

        evidence(
            "standalone-skill-s8b",
            dict(
                register=exchange(reg),
                binding=exchange(binding_resp),
                proposal_s8a=exchange(prop_resp),
                review=exchange(rev_resp),
                s8b_verify=exchange(s8b_resp),
                freeze=exchange(freeze_resp),
                submit_batch=exchange(submit_resp),
                batch_detail=exchange(detail_resp),
                candidate_run_readback=exchange(run_readback),
                tampered_package_root_409=dict(
                    http=exchange(tampered_resp),
                    trials=trial_count(engine, "standalone-tampered-root"),
                ),
            ),
        )


def test_no_harness_skill_exploratory_allowed_and_standard_409(http, engine, s8_repos, evidence):
    """Acceptance #2.4: eval_dir=NULL Skill allows exploratory eval, blocks S8b/standard (409)."""
    reg_body = dict(
        skill_id="explore-only",
        platform_a_name="explore-only",
        display_name="Exploratory Skill Without Offline Suite",
        git_repo_id="mini_skill_repo",
        skill_dir="skills/ci-self-healing",
        eval_dir=None,
        sealed_evidence_path=None,
        verified_eval_ref=None,
        supported_entry_scenarios=[MR],
    )
    reg = http.post("/api/v1/skills", json=reg_body)
    assert reg.status_code == 200, reg.text
    binding = bind_scope(http, "explore-only", MR, "product", product_id="gamma")
    add_sample(http, "gamma-explore-1", product="gamma", tier="product", grade="p1_core")
    freeze_resp = http.post(EVAL + "/datasets/freeze", json={"dataset_version": "explore-ds-v1"})
    dataset = checked(freeze_resp)

    preview_resp = http.post(
        EVAL + "/samples/query",
        json=dict(
            skill_id="explore-only",
            dataset_version="explore-ds-v1",
            is_standard_release=False,
        ),
    )
    assert {s["sample_id"] for s in checked(preview_resp)["deduped_samples"]} == {"gamma-explore-1"}

    pkg_digest = compute_tree_digest(ROOT / "fixtures/mini_skill_repo", packaged=True)
    ref = {"generic_skill_sha256": "1" * 64, "enterprise_bundle_sha256": pkg_digest}
    explore_batch = http.post(
        EVAL + "/batches",
        json=dict(
            skill_id="explore-only",
            batch_run_id="explore-batch-1",
            dataset_version="explore-ds-v1",
            dataset_manifest_sha256=dataset["manifest_sha256"],
            is_standard_release=False,
            optimization_goal="efficiency",
            gate_rule_version="v1",
            baseline_skill_ref=ref,
            candidate_skill_ref=ref,
        ),
    )
    assert explore_batch.status_code == 200, explore_batch.text
    explore_detail = http.get(EVAL + "/batches/explore-batch-1")
    assert len(checked(explore_detail)["runs"]) == 2

    s8a_resp = manual(
        http,
        s8_repos,
        "skills/ci-self-healing/references/verification.md",
        repo="mini_skill_repo",
        skill_id="explore-only",
    )
    assert s8a_resp.status_code == 409 and "offline suite" in s8a_resp.text.lower(), s8a_resp.text

    s8b_resp = http.post(
        WB + "/s8b/verify",
        json={"skill_id": "explore-only", "proposal_ids": ["missing-proposal"]},
    )
    assert s8b_resp.status_code == 409 and "offline suite" in s8b_resp.text.lower(), s8b_resp.text

    std_resp = http.post(
        EVAL + "/batches",
        json=dict(
            skill_id="explore-only",
            batch_run_id="explore-std-blocked",
            dataset_version="explore-ds-v1",
            dataset_manifest_sha256=dataset["manifest_sha256"],
            is_standard_release=True,
            optimization_goal="efficiency",
            gate_rule_version="v1",
            baseline_skill_ref=ref,
            candidate_skill_ref=ref,
        ),
    )
    assert std_resp.status_code == 409, std_resp.text
    assert trial_count(engine, "explore-std-blocked") == 0

    with engine.connect() as db:
        receipt_count = int(
            db.scalar(
                text("SELECT count(*) FROM s8_check_receipts WHERE skill_id = :id"),
                {"id": "explore-only"},
            )
            or 0
        )
    assert receipt_count == 0

    evidence(
        "no-harness-409",
        dict(
            register=exchange(reg),
            binding=binding,
            exploratory_preview=exchange(preview_resp),
            exploratory_batch=exchange(explore_batch),
            exploratory_detail=exchange(explore_detail),
            s8a_proposal_409=exchange(s8a_resp),
            s8b_verify_409=exchange(s8b_resp),
            standard_batch_409=dict(
                http=exchange(std_resp),
                trials=trial_count(engine, "explore-std-blocked"),
            ),
            s8_receipt_count=receipt_count,
        ),
    )
