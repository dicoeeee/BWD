import difflib
import json

import pytest
from fastapi.testclient import TestClient
from s8_fixtures import (
    CAT,
    GENERIC,
    NOTE,
    PROFILE,
    SKILL,
    WB,
    checked,
    manual,
    review,
    s8_repos,
    verify,
)
from sqlalchemy.orm import Session

from bwd.adapters.git import git
from bwd.apps.api.main import create_app
from bwd.kernel.models import S8CheckReceipt, Skill

__all__ = ["s8_repos"]


@pytest.fixture
def client(s8_repos, demo_targets):
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as http:
        yield http


def test_merged_approved_changes_cross_byte_limit(client, s8_repos):
    old = (s8_repos.root / GENERIC / SKILL).read_text()
    limit = len(old.encode()) * 3 // 100
    addition = "x" * (limit // 2 + 1)
    approved = []
    for line_no in [1, -1]:
        lines = old.splitlines(True)
        lines[line_no] = lines[line_no].rstrip("\n") + addition + "\n"
        diff = "".join(
            difflib.unified_diff(old.splitlines(True), lines, "a/" + SKILL, "b/" + SKILL, n=1)
        )
        p = checked(manual(client, s8_repos, SKILL, repo=GENERIC, git_diff_text=diff))
        assert p["status"] == "NEEDS_SPEC_REVIEW"
        approved.append(
            checked(
                review(
                    client,
                    p,
                    confirmed_clause_ids=[i["behavior_id"] for i in p["spec_review_items"]],
                )
            )
        )
    result = verify(client, *approved)
    assert result.status_code == 409 and "3%" in result.json()["message"]
    assert not git(s8_repos.root / (GENERIC + ".git"), "tag", "--list")


@pytest.mark.parametrize(
    "file,invalid",
    [
        (PROFILE, '{"categories":[]}'),
        ("enterprise-policy.json", '{"ban_rules":"invalid"}'),
        (
            "enterprise_output_spec.json",
            '{"files_key":"other","repo_key":"repo_id","path_key":"path"}',
        ),
    ],
)
def test_merged_package_revalidates_actual_enterprise_files(
    client, s8_repos, file, invalid, monkeypatch
):
    p = checked(manual(client, s8_repos, NOTE, repo=GENERIC, change=lambda s: s + "\n"))
    checked(review(client, p))
    from bwd.domains.workbench._internal import s8_checks

    assemble = s8_checks.assemble

    def corrupt_merged_input(*args, **kwargs):
        bundle = assemble(*args, **kwargs)
        (bundle / "enterprise" / file).write_text(invalid)
        return bundle

    monkeypatch.setattr(s8_checks, "assemble", corrupt_merged_input)
    assert verify(client, p).status_code == 409
    assert checked(client.get(WB + "/s8b/receipts")) == []


def test_real_skipped_case_and_generic_branch_constraint(client, s8_repos, engine):
    tree = s8_repos.root / GENERIC
    path = tree / CAT
    cases = json.loads(path.read_text())
    cases[1]["skip"] = True
    path.write_text(json.dumps(cases) + "\n")
    git(tree, "commit", "-qam", "Trusted suite with declared skip")
    ref = "refs/heads/verified-skip"
    git(tree, "push", str(s8_repos.root / (GENERIC + ".git")), "HEAD:" + ref)
    with Session(engine) as db, db.begin():
        db.get_one(Skill, "ci-self-healing").verified_eval_ref = ref
    p = checked(manual(client, s8_repos))
    assert p["status"] == "s8a_blocked" and "skipped" in p["blocking_error"]
    with Session(engine) as db, db.begin():
        db.get_one(Skill, "ci-self-healing").allowed_skips = ["MINI-002"]
    ok = checked(manual(client, s8_repos))
    assert ok["status"] == "pending_review"
    p = checked(
        manual(
            client, s8_repos, SKILL, repo=GENERIC, change=lambda s: s.replace("构建排错", "MR-only")
        )
    )
    assert p["status"] == "s8a_blocked"


def test_runtime_eval_and_sealed_evidence_miss(client, s8_repos, engine):
    checked(manual(client, s8_repos))
    p = checked(manual(client, s8_repos))

    def receipt(pid):
        with Session(engine) as db:
            return db.get_one(S8CheckReceipt, pid)

    previous = receipt(p["s8a_receipt_id"])
    assert previous.cache_reused
    with Session(engine) as db, db.begin():
        db.get_one(Skill, "ci-self-healing").runtime_config_json = {
            "BWD_OFFLINE_PROFILE": "alternate"
        }
    p = checked(manual(client, s8_repos))
    changed = receipt(p["s8a_receipt_id"])
    assert not changed.cache_reused and "regression" in changed.check_summary_json
    tree = s8_repos.root / GENERIC
    path = tree / "evals/ci-self-healing/sealed/result.json"
    path.write_text(path.read_text() + "\n")
    git(tree, "commit", "-qam", "new sealed capture")
    git(tree, "push", str(s8_repos.root / (GENERIC + ".git")), "HEAD:refs/heads/verified-eval")
    with Session(engine) as db, db.begin():
        db.get_one(Skill, "ci-self-healing").verified_eval_ref = "refs/heads/verified-eval"
    checked_p = checked(manual(client, s8_repos))
    final = receipt(checked_p["s8a_receipt_id"])
    assert not final.cache_reused and "regression" in final.check_summary_json
    for key in ("verified_eval_commit", "sealed_evidence_sha256"):
        assert final.verified_baseline_json[key] != changed.verified_baseline_json[key]


def test_multi_repository_candidate_packages_only_checked_commits(client, s8_repos, monkeypatch):
    from bwd.adapters.mock.skill_harness import MiniFixtureHarness
    from bwd.kernel.digests import compute_tree_digest

    ref = "skills/ci-self-healing/references/verification.md"
    generic = checked(
        manual(client, s8_repos, ref, repo=GENERIC, change=lambda s: s.replace("对比", "比较"))
    )
    checked(
        review(
            client,
            generic,
            confirmed_clause_ids=[i["behavior_id"] for i in generic["spec_review_items"]],
        )
    )
    config = checked(manual(client, s8_repos))
    kb_repo = "bwd-kb-alpha"
    entry = s8_repos.file(kb_repo, "KNW-0001").relative_to(s8_repos.root / kb_repo).as_posix()
    knowledge = checked(manual(client, s8_repos, entry, repo=kb_repo))
    checked(review(client, config))
    checked(review(client, knowledge))
    suite = MiniFixtureHarness.run_offline_suite

    def leave_cache(self, tree, sealed, output, **kwargs):
        result = suite(self, tree, sealed, output, **kwargs)
        (tree / "skills/ci-self-healing/run-cache.tmp").write_bytes(b"runner scratch")
        return result

    monkeypatch.setattr(MiniFixtureHarness, "run_offline_suite", leave_cache)
    candidate = checked(verify(client, generic, config, knowledge))
    assert set(candidate["proposal_ids"]) == {
        p["proposal_id"] for p in (generic, config, knowledge)
    }
    tag = candidate["candidate_tag"]
    with s8_repos.host.open_worktree(GENERIC, tag) as tree:
        assert not (tree / "bundle/run-cache.tmp").exists()
        assert "比较" in (tree / "bundle/references/verification.md").read_text()
        assert "核对工具链版本" in (tree / "bundle/enterprise/case-source.md").read_text()
        assert (
            compute_tree_digest(tree / "bundle", packaged=True)
            == candidate["enterprise_bundle_sha256"]
        )
    with s8_repos.host.open_worktree(kb_repo, tag) as tree:
        assert "核对工具链版本" in (tree / entry).read_text()
