"""Real Git and PostgreSQL checks for registry-bound S8 execution."""

import json
import shutil
import subprocess

import pytest
from eval_fixtures import REVIEWER, sample
from s8_fixtures import ENTERPRISE, GENERIC, PROFILE, patch, profile_change, s8_repos
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bwd.adapters.git import git
from bwd.apps.bootstrap import build_proposals
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.errors import ConflictError
from bwd.kernel.models import ImprovementProposal, KbSnapshot, S8CheckReceipt, Skill, SkillBinding
from bwd.kernel.settings import Settings

__all__ = ["s8_repos"]

SKILL_DIR = "packages/local"
EVAL_DIR = "offline/local"
SEALED = "evidence/frozen"
BASE = """#!/bin/sh
# Local validation
test "$1" = local_compile
printf "%s\\n" entry
true
true
true
true
true
true
# Additional checks
exit 0
"""
RUNNER = SKILL_DIR + "/scripts/entry"


def publish(repos, tree, ref="refs/heads/main"):
    git(tree, "add", ".")
    git(tree, "commit", "-qm", "Additional registry fixture")
    git(tree, "push", str(repos.root / (GENERIC + ".git")), "HEAD:" + ref)
    return git(tree, "rev-parse", "HEAD").strip()


@pytest.fixture
def s8(s8_repos, engine):
    runner = build_proposals(Settings(), engine=engine).s8
    with Session(engine) as db:
        yield db, runner


def registry_skill(db, key, **changes):
    values = dict(
        skill_id=key,
        platform_a_name=key,
        display_name=key,
        git_repo_id=GENERIC,
        skill_dir=SKILL_DIR,
        eval_dir=EVAL_DIR,
        sealed_evidence_path=SEALED,
        verified_ref="main",
        verified_eval_ref="main",
        supported_entry_scenarios=["mr_pipeline"],
        runtime_config_json={"S8_TEST_PROFILE": "registry"},
    )
    row = Skill(**(values | changes))
    db.add(row)
    db.flush()
    return row


@pytest.fixture
def custom_tree(s8_repos):
    tree = s8_repos.root / GENERIC
    skill, suite = tree / SKILL_DIR, tree / EVAL_DIR
    skill.parent.mkdir()
    suite.parent.mkdir()
    shutil.copytree(tree / "skills/ci-self-healing", skill)
    shutil.copytree(tree / "evals/ci-self-healing", suite)
    sealed = tree / SEALED
    sealed.parent.mkdir()
    (suite / "sealed").rename(sealed)
    (skill / "scripts").mkdir()
    (tree / RUNNER).write_text(BASE)
    cases = suite / "cases.json"
    rows = json.loads(cases.read_text())
    rows[1]["skip"] = True
    cases.write_text(json.dumps(rows))
    behaviors = suite / "behaviors.json"
    behaviors.write_text(behaviors.read_text().replace("skills/ci-self-healing", SKILL_DIR))
    harness = suite / "eval.py"
    harness.write_text(
        "import os\n"
        + harness.read_text()
        .replace("skills/ci-self-healing", SKILL_DIR)
        .replace(
            "    args = parser.parse_args()",
            "    args = parser.parse_args()\n"
            '    assert os.environ["S8_TEST_PROFILE"] == "registry"',
        )
    )
    publish(s8_repos, tree)
    return tree


def proposal(db, key, skill_id, repo, base, path, old, new):
    row = ImprovementProposal(
        proposal_id=key,
        title=key,
        skill_id=skill_id,
        week_key="2026-W50",
        improvement_layer="working_guide",
        risk_level="medium",
        status="approved",
        target_files=[path],
        git_diff_text=patch(path, old, new),
        recommended_eval_tags={"target_repo": repo, "base_version": base},
    )
    db.add(row)
    db.flush()
    return row


def verify(s8, *rows):
    db, runner = s8
    for row in rows:
        proof = runner.run(db, [row])
        assert proof.check_summary_json.get("passed"), proof.blocking_error
        row.s8a_receipt_id = proof.receipt_id
    return runner.run(db, rows, merged=True)


def test_registry_standalone_mr_only_package(s8, s8_repos, custom_tree):
    db, runner = s8
    config = registry_skill(db, "standalone", allowed_skips=["MINI-002"])
    ref = runner.git.resolve_commit(GENERIC, config.verified_ref)
    new = '#!/bin/sh\n# MR-only entry\ntest -n "$CI_MERGE_REQUEST_IID"\n'
    row = proposal(db, "mr-only", config.skill_id, GENERIC, ref, RUNNER, BASE, new)
    receipt = verify(s8, row)
    assert receipt.check_summary_json.get("passed"), receipt.blocking_error
    saved = db.get_one(S8CheckReceipt, receipt.receipt_id)
    coords = saved.check_summary_json
    assert (saved.skill_id, coords["candidate_repo"], coords["package_root"]) == (
        config.skill_id,
        GENERIC,
        SKILL_DIR,
    )
    tag_ref = "refs/tags/" + coords["candidate_tag"]
    assert runner.git.resolve_commit(GENERIC, tag_ref) == coords["candidate_commit"]
    with runner.git.open_worktree(GENERIC, tag_ref) as tree:
        assert (tree / RUNNER).read_text() == new
        assert not (tree / "bundle").exists()
        assert compute_tree_digest(tree / SKILL_DIR) == receipt.generic_skill_sha256
        assert (
            compute_tree_digest(tree / SKILL_DIR, packaged=True) == receipt.enterprise_bundle_sha256
        )


@pytest.mark.parametrize("path", [EVAL_DIR + "/cases.json", SEALED + "/result.json"])
def test_reject_diff_against_trusted_inputs(s8, custom_tree, path):
    db, runner = s8
    config = registry_skill(db, "protected", allowed_skips=["MINI-002"])
    ref = runner.git.resolve_commit(GENERIC, config.verified_ref)
    old = (custom_tree / path).read_text()
    row = proposal(db, "tamper", config.skill_id, GENERIC, ref, path, old, old.rstrip() + "\n\n")
    receipt = runner.run(db, [row])
    assert "trusted" in (receipt.blocking_error or "").lower()


def test_no_suite_and_mixed_skill_fail_before_receipts(s8):
    db, runner = s8
    registry_skill(db, "explore", eval_dir=None, sealed_evidence_path=None, verified_eval_ref=None)
    a = ImprovementProposal(skill_id="explore")
    b = ImprovementProposal(skill_id="ci-self-healing")
    with pytest.raises(ConflictError, match="offline suite"):
        runner.run(db, [a], merged=True)
    with pytest.raises(ConflictError, match="same Skill"):
        runner.run(db, [a, b], merged=True)
    assert db.scalar(select(func.count()).select_from(S8CheckReceipt)) == 0


def test_skill_cache_isolated_and_kb_shared(s8, s8_repos, custom_tree):
    db, runner = s8
    a = registry_skill(db, "a", allowed_skips=["MINI-002"])
    b = registry_skill(db, "b", allowed_skips=["MINI-002"])
    repo = "bwd-kb-alpha"
    path = s8_repos.file(repo, "KNW-0001").relative_to(s8_repos.root / repo).as_posix()
    old = (s8_repos.root / repo / path).read_text()
    pin = runner.git.resolve_commit(repo, "main")

    def first_check(key, skill):
        row = proposal(db, key, skill.skill_id, repo, pin, path, old, old + "New guidance.\n")
        r = runner.run(db, [row])
        assert r.check_summary_json.get("passed"), r.blocking_error
        row.s8a_receipt_id = r.receipt_id
        return row, r

    row, first = first_check("a-first", a)
    _, cached = first_check("a-next", a)
    _, separate = first_check("b-first", b)
    assert not first.cache_reused and cached.cache_reused and not separate.cache_reused
    assert cached.check_summary_json["generic_receipt_id"] == first.receipt_id
    for key in ("skill_id", "skill_dir", "eval_dir", "sealed_evidence_sha256"):
        assert key in first.verified_baseline_json
    a.runtime_config_json = a.runtime_config_json | {"EXTRA": "1"}
    row, changed = first_check("a-changed", a)
    assert not changed.cache_reused
    merged = runner.run(db, [row], merged=True)
    assert merged.check_summary_json.get("passed"), merged.blocking_error
    assert merged.skill_id == a.skill_id
    snapshot = db.get_one(KbSnapshot, merged.check_summary_json["candidate_snapshot_id"])
    assert set(snapshot.repo_commits) == set(runner.kb.repo_ids)
    assert snapshot.repo_commits[repo]["commit_sha"] != pin


def test_policy_migration_uses_target_skill_evaluation_eligibility(s8, s8_repos):
    db, runner = s8
    config = registry_skill(
        db,
        "policy-skill",
        skill_dir="skills/ci-self-healing",
        eval_dir="evals/ci-self-healing",
        sealed_evidence_path="evals/ci-self-healing/sealed",
        enterprise_repo_id=ENTERPRISE,
        verified_enterprise_ref="refs/bwd/seed",
    )
    db.add(
        SkillBinding(
            skill_id=config.skill_id,
            binding_id="alpha-policy",
            scope_level="product",
            product_id="alpha",
            entry_scenario="mr_pipeline",
        )
    )
    db.flush()
    db.commit()
    for product in ("alpha", "beta"):
        runner.samples.upsert_sample(
            sample(
                product,
                product_id=product,
                sample_tier="product",
                sample_grade="p1_core",
                is_must_pass=False,
                eval_category_code="build/toolchain",
                status="active",
                expected_disposition="must_handoff_or_ban",
                expected_route="policy_ban",
            ),
            actor=REVIEWER,
        )
    pin = runner.git.resolve_commit(ENTERPRISE, "main")
    old = (s8_repos.root / ENTERPRISE / PROFILE).read_text()
    row = proposal(
        db, "policy", config.skill_id, ENTERPRISE, pin, PROFILE, old, profile_change(old)
    )
    receipt = runner.run(db, [row])
    assert receipt.check_summary_json.get("passed"), receipt.blocking_error
    assert row.affected_eval_sample_ids == ["alpha"]


def test_candidate_local_entry_runs_from_final_tag(s8, s8_repos, custom_tree):
    db, runner = s8
    suite = custom_tree / EVAL_DIR / "eval.py"
    suite.write_text(
        suite.read_text().replace(
            "    args = parser.parse_args()",
            "    args = parser.parse_args()\n"
            '    if args.suite == "isolation":\n'
            "        import subprocess\n"
            f'        subprocess.run(["/bin/sh", "{RUNNER}", "local_compile"], '
            'env={"PATH": "/usr/bin:/bin"}, check=True, capture_output=True)',
        )
    )
    pin = publish(s8_repos, custom_tree)
    config = registry_skill(
        db,
        "multi-entry",
        allowed_skips=["MINI-002"],
        supported_entry_scenarios=["mr_pipeline", "local_compile"],
    )
    safe = BASE.replace("# Local validation", 'echo "diagnostic: ${CI_MERGE_REQUEST_IID:-none}"')
    ok = proposal(db, "safe", config.skill_id, GENERIC, pin, RUNNER, BASE, safe)
    receipt = verify(s8, ok)
    assert receipt.check_summary_json.get("passed"), receipt.blocking_error
    tag = receipt.check_summary_json["candidate_tag"]
    with runner.git.open_worktree(GENERIC, "refs/tags/" + tag) as tree:
        subprocess.run(
            ["/bin/sh", RUNNER, "local_compile"],
            cwd=tree,
            env={"PATH": "/usr/bin:/bin"},
            check=True,
        )
    first = BASE.replace("# Local validation", "set -e")
    second = BASE.replace("# Additional checks", 'test "$1" = mr_pipeline')
    p = proposal(db, "strict", config.skill_id, GENERIC, pin, RUNNER, BASE, first)
    q = proposal(db, "diagnostic", config.skill_id, GENERIC, pin, RUNNER, BASE, second)
    failed = verify(s8, p, q)
    assert (failed.blocking_error or "").startswith("isolation:")
    assert "candidate_tag" not in failed.check_summary_json


@pytest.mark.parametrize("unsafe", ["repository", "skill", "eval", "sealed"])
def test_registry_consumer_rejects_unsafe_paths(s8, s8_repos, custom_tree, unsafe):
    db, runner = s8
    if unsafe == "repository":
        skill = registry_skill(db, "unsafe", git_repo_id="unregistered")
        message = "allowlist"
    else:
        paths = {"skill": SKILL_DIR, "eval": EVAL_DIR, "sealed": SEALED}
        path = custom_tree / paths[unsafe]
        moved = path.with_name(path.name + "-original")
        path.rename(moved)
        path.symlink_to(moved.name, target_is_directory=True)
        publish(s8_repos, custom_tree)
        skill = registry_skill(db, "unsafe")
        message = "Symbolic link"
    with pytest.raises(ConflictError, match=message):
        runner.run(db, [ImprovementProposal(skill_id=skill.skill_id)], merged=True)
