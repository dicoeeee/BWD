"""Targeted regression tests for Ticket 11b S8 review closure items 1 & 2."""

import json
import shutil

from eval_fixtures import active
from fastapi.testclient import TestClient
from rework11_fixtures import publish_files, reviewer, s8_repos
from s8_fixtures import (
    ENTERPRISE,
    GENERIC,
    GUIDE,
    NOTE,
    PROFILE,
    WB,
    checked,
    manual,
    profile_change,
    review,
    verify,
)
from sqlalchemy.orm import Session
from test_s8_registry_engine import (
    EVAL_DIR,
    RUNNER,
    SKILL_DIR,
    custom_tree,
    proposal,
    publish,
    registry_skill,
    s8,
)
from workbench_fixtures import task

from bwd.adapters.git import git
from bwd.apps.api.main import create_app
from bwd.kernel.models import Skill, SkillBinding

__all__ = ["custom_tree", "reviewer", "s8", "s8_repos"]


def _make_enterprise_repo(repos, name: str, guide_text: str) -> str:
    tree = repos.root / name
    shutil.copytree(repos.root / ENTERPRISE, tree, ignore=shutil.ignore_patterns(".git"))
    (tree / GUIDE).write_text(guide_text)
    git(tree, "init", "-q", "--template=", "-b", "main")
    git(tree, "add", ".")
    git(tree, "commit", "-qm", "other enterprise fixture")
    bare = repos.root / (name + ".git")
    git(tree, "clone", "--bare", ".", str(bare))
    git(bare, "update-ref", "refs/bwd/seed", "main")
    return git(bare, "rev-parse", "refs/bwd/seed").strip()


def _upsert_pair(service, key: str, **extra) -> None:
    for disp, route in (("must_handoff_or_ban", "policy_ban"), ("must_fix", "standard_flow")):
        active(
            service,
            key,
            sample_tier="product",
            sample_grade="p1_core",
            is_must_pass=False,
            eval_category_code="build/toolchain",
            expected_disposition=disp,
            expected_route=route,
            **extra,
        )


def test_shared_repo_pin_ignores_other_skill_bundle_and_keeps_owner_bundle(
    s8_repos, custom_tree, engine, demo_targets, monkeypatch
):
    other_ent, other_guide = "enterprise-other", "other skill enterprise guide\n"
    other_seed = _make_enterprise_repo(s8_repos, other_ent, other_guide)
    bare = s8_repos.root / (GENERIC + ".git")
    git(bare, "update-ref", "refs/bwd/seed", "main")
    monkeypatch.setenv("BWD_SKILL_REPO_IDS", json.dumps([GENERIC, ENTERPRISE, other_ent]))

    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as http:
        p_a = checked(manual(http, s8_repos, change=lambda s: s + "Skill A updated guide\n"))
        checked(review(http, p_a))
        tag_a = checked(verify(http, p_a))["candidate_tag"]

        shared_ref = "refs/bwd/shared-pin"
        git(bare, "update-ref", shared_ref, tag_a)
        with Session(engine) as db, db.begin():
            db.get_one(Skill, "ci-self-healing").verified_ref = shared_ref
            registry_skill(
                db,
                "other-layered",
                skill_dir=SKILL_DIR,
                eval_dir=EVAL_DIR,
                sealed_evidence_path="evidence/frozen",
                verified_ref=shared_ref,
                verified_eval_ref="main",
                enterprise_repo_id=other_ent,
                verified_enterprise_ref="refs/bwd/seed",
                allowed_skips=["MINI-002"],
            )

        configs_b = checked(http.get(WB + "/configs", params={"skill_id": "other-layered"}))
        guide_b = next(c for c in configs_b if c["target_repo"] == other_ent and c["path"] == GUIDE)
        assert (guide_b["base_version"], guide_b["content"]) == (other_seed, other_guide)

        p_b = checked(
            manual(
                http,
                s8_repos,
                RUNNER,
                repo=GENERIC,
                skill_id="other-layered",
                base_version=shared_ref,
                change=lambda s: s.replace("# Additional checks", "# Skill B check"),
            )
        )
        assert p_b["status"] == "pending_review", p_b["blocking_error"]
        checked(review(http, p_b))
        cand_b = checked(verify(http, p_b))
        files_b = s8_repos.host.read_tree(GENERIC, cand_b["candidate_commit"])
        assert files_b["bundle/enterprise/" + GUIDE].content.decode() == other_guide

        configs_a = checked(http.get(WB + "/configs", params={"skill_id": "ci-self-healing"}))
        guide_a = next(
            c for c in configs_a if c["target_repo"] == ENTERPRISE and c["path"] == GUIDE
        )
        assert "Skill A updated guide" in guide_a["content"]

        p_a2 = checked(
            manual(
                http,
                s8_repos,
                NOTE,
                repo=GENERIC,
                base_version=shared_ref,
                change=lambda s: s + "follow-up\n",
            )
        )
        assert p_a2["status"] == "pending_review", p_a2["blocking_error"]
        checked(review(http, p_a2))
        cand_a2 = checked(verify(http, p_a2))
        files_a2 = s8_repos.host.read_tree(GENERIC, cand_a2["candidate_commit"])
        assert "Skill A updated guide" in files_a2["bundle/enterprise/" + GUIDE].content.decode()


def test_shared_repo_pin_ignores_other_skill_bundle_even_with_same_skill_dir(
    reviewer, s8_repos, engine, monkeypatch
):
    other_ent, other_guide = "enterprise-clone", "clone skill enterprise guide\n"
    other_seed = _make_enterprise_repo(s8_repos, other_ent, other_guide)
    monkeypatch.setenv("BWD_SKILL_REPO_IDS", json.dumps([GENERIC, ENTERPRISE, other_ent]))

    p_a = checked(manual(reviewer, s8_repos, change=lambda s: s + "Primary skill guide\n"))
    checked(review(reviewer, p_a))
    tag_a = checked(verify(reviewer, p_a))["candidate_tag"]

    shared_ref = "refs/bwd/shared-same-dir"
    git(s8_repos.root / (GENERIC + ".git"), "update-ref", shared_ref, tag_a)
    with Session(engine) as db, db.begin():
        registry_skill(
            db,
            "same-dir-layered",
            skill_dir="skills/ci-self-healing",
            eval_dir="evals/ci-self-healing",
            sealed_evidence_path="evals/ci-self-healing/sealed",
            verified_ref=shared_ref,
            verified_eval_ref="main",
            enterprise_repo_id=other_ent,
            verified_enterprise_ref="refs/bwd/seed",
        )

    configs_c = checked(reviewer.get(WB + "/configs", params={"skill_id": "same-dir-layered"}))
    guide_c = next(c for c in configs_c if c["target_repo"] == other_ent and c["path"] == GUIDE)
    assert (guide_c["base_version"], guide_c["content"]) == (other_seed, other_guide)


def test_legacy_bundle_without_trailers_serves_owner_only(s8, s8_repos, custom_tree):
    _, runner = s8
    other_ent = "enterprise-legacy-other"
    other_seed = _make_enterprise_repo(s8_repos, other_ent, "legacy other\n")

    tree = s8_repos.root / GENERIC
    bundle = tree / "bundle"
    if bundle.exists():
        shutil.rmtree(bundle)
    shutil.copytree(tree / "skills/ci-self-healing", bundle)
    shutil.copytree(
        s8_repos.root / ENTERPRISE, bundle / "enterprise", ignore=shutil.ignore_patterns(".git")
    )
    (bundle / "enterprise" / GUIDE).write_text("legacy packaged guide\n")
    legacy_pin = publish(s8_repos, tree, "refs/heads/legacy-bundle")

    owner_commit = runner.git.verified_enterprise_commit(
        GENERIC,
        legacy_pin,
        ENTERPRISE,
        "refs/bwd/seed",
        skill_id="ci-self-healing",
        skill_dir="skills/ci-self-healing",
    )
    assert (
        runner.git.read_tree(ENTERPRISE, owner_commit)[GUIDE].content.decode()
        == "legacy packaged guide\n"
    )
    other_commit = runner.git.verified_enterprise_commit(
        GENERIC,
        legacy_pin,
        other_ent,
        "refs/bwd/seed",
        skill_id="other-layered",
        skill_dir=SKILL_DIR,
    )
    assert other_commit == other_seed


def test_rebound_production_sample_keeps_project_scope_and_cross_product_isolation(
    s8, s8_repos, monkeypatch
):
    db, runner = s8
    project_profile = "projects/alpha/core/" + PROFILE
    original = (s8_repos.root / ENTERPRISE / PROFILE).read_text()
    pin = publish_files(s8_repos, {project_profile: original}, verified=True)

    config = registry_skill(
        db,
        "rebound-skill",
        skill_dir="skills/ci-self-healing",
        eval_dir="evals/ci-self-healing",
        sealed_evidence_path="evals/ci-self-healing/sealed",
        enterprise_repo_id=ENTERPRISE,
        verified_enterprise_ref="refs/bwd/seed",
    )
    db.add(
        SkillBinding(
            skill_id=config.skill_id,
            binding_id="alpha-rebound",
            scope_level="product",
            product_id="alpha",
            entry_scenario="mr_pipeline",
        )
    )
    t1 = task(db, "task-alpha-core", product="alpha", project="core")
    t2 = task(db, "task-alpha-gw", product="alpha", project="gateway")
    t3 = task(db, "task-beta-web", product="beta", project="web")
    assert {t1.skill_id, t2.skill_id, t3.skill_id} == {"ci-self-healing"}
    db.commit()

    for key, prod, src, hint in (
        ("alpha-core-prod", "alpha", "task-alpha-core", "wrong"),
        ("alpha-gw-prod", "alpha", "task-alpha-gw", "core"),
        ("alpha-cross-prod", "alpha", "task-beta-web", "core"),
        ("beta-ineligible", "beta", "task-beta-web", "web"),
    ):
        _upsert_pair(
            runner.samples,
            key,
            product_id=prod,
            source_task_id=src,
            lineage_id="lin_" + key,
            scoring_spec_json={"module": hint},
        )

    read_details: list[str] = []
    orig_get = runner.samples.get_sample_version
    monkeypatch.setattr(
        runner.samples,
        "get_sample_version",
        lambda sid, ver: (read_details.append(sid), orig_get(sid, ver))[1],
    )

    row = proposal(
        db,
        "rebound-project-profile",
        config.skill_id,
        ENTERPRISE,
        pin,
        project_profile,
        original,
        profile_change(original),
    )
    receipt = runner.run(db, [row])
    assert receipt.check_summary_json.get("passed"), receipt.blocking_error
    assert row.affected_eval_sample_ids == ["alpha-core-prod"]
    assert read_details and set(read_details) == {"alpha-core-prod"}

    beta_profile = "projects/beta/web/" + PROFILE
    pin2 = publish_files(s8_repos, {beta_profile: original}, verified=True)
    read_details.clear()
    row_beta = proposal(
        db,
        "beta-project-profile",
        config.skill_id,
        ENTERPRISE,
        pin2,
        beta_profile,
        original,
        profile_change(original),
    )
    receipt_beta = runner.run(db, [row_beta])
    assert receipt_beta.check_summary_json.get("passed"), receipt_beta.blocking_error
    assert row_beta.affected_eval_sample_ids == []
    assert read_details == []


def test_confirm_rejects_ineligible_migration_without_reading_details(
    reviewer, s8_repos, engine, monkeypatch
):
    from bwd.adapters.mock.eval_service_mock import EvalServiceMock
    from bwd.apps.bootstrap import build_proposals
    from bwd.kernel.settings import Settings

    with Session(engine) as db, db.begin():
        config = registry_skill(
            db,
            "fence-confirm-skill",
            skill_dir="skills/ci-self-healing",
            eval_dir="evals/ci-self-healing",
            sealed_evidence_path="evals/ci-self-healing/sealed",
            enterprise_repo_id=ENTERPRISE,
            verified_enterprise_ref="refs/bwd/seed",
        )
        db.add(
            SkillBinding(
                skill_id=config.skill_id,
                binding_id="alpha-fence-confirm",
                scope_level="product",
                product_id="alpha",
                entry_scenario="mr_pipeline",
            )
        )
    _upsert_pair(
        build_proposals(Settings(), engine=engine).s8.samples, "alpha-fence", product_id="alpha"
    )
    p = checked(
        manual(reviewer, s8_repos, PROFILE, skill_id="fence-confirm-skill", change=profile_change)
    )
    assert p["affected_eval_sample_ids"] == ["alpha-fence"]
    with Session(engine) as db, db.begin():
        db.get_one(SkillBinding, "alpha-fence-confirm").status = "inactive"
    read_details: list[str] = []
    orig_get = EvalServiceMock.get_sample_version
    monkeypatch.setattr(
        EvalServiceMock,
        "get_sample_version",
        lambda self, sid, ver: (read_details.append(sid), orig_get(self, sid, ver))[1],
    )
    assert review(reviewer, p, confirmed_migration_ids=["alpha-fence"]).status_code == 409
    assert read_details == []
