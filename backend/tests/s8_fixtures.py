"""Small real Git checkouts and HTTP helpers shared by workbench and evaluation tests."""

import difflib
import json
import shutil

import pytest

from bwd.adapters.git import git
from bwd.kernel.settings import ROOT

WB = "/api/v1/workbench"
EVAL = "/api/v1/eval"
GENERIC = "mini_skill_repo"
ENTERPRISE = "enterprise-configs"
SKILL = "skills/ci-self-healing/SKILL.md"
CAT = "evals/ci-self-healing/cases.json"
PROFILE = "classification-profile.json"
GUIDE = "case-source.md"
REF = "skills/ci-self-healing/references/verification.md"
NOTE = "skills/ci-self-healing/references/notes.md"


def patch(path, old, new):
    return "".join(
        difflib.unified_diff(
            old.splitlines(keepends=True), new.splitlines(keepends=True), "a/" + path, "b/" + path
        )
    )


@pytest.fixture
def s8_repos(tmp_path, monkeypatch, kb_repo_template):
    repos = kb_repo_template.copy_to(tmp_path / "git")
    fixtures = ROOT / "fixtures"
    for name, source in [(GENERIC, "mini_skill_repo"), (ENTERPRISE, "enterprise_configs")]:
        tree = repos.root / name
        shutil.copytree(fixtures / source, tree)
        if name == ENTERPRISE:
            shutil.copy(fixtures / "eval_inputs/enterprise_output_spec.json", tree)
        else:
            (tree / NOTE).write_text("# Additional notes\n")
        git(tree, "init", "-q", "--template=", "-b", "main")
        git(tree, "add", ".")
        git(tree, "commit", "-qm", "fixture")
        bare = repos.root / (name + ".git")
        git(tree, "clone", "--bare", ".", str(bare))
        git(bare, "update-ref", "refs/bwd/seed", "main")
    monkeypatch.setenv("BWD_DEMO_GIT_DIR", str(repos.root))
    return repos


def manual(client, repos, path=GUIDE, *, repo=ENTERPRISE, change=None, **extra):
    old = (repos.root / repo / path).read_text()
    new = change(old) if change else old + "核对工具链版本。\n"
    body = (
        dict(
            target_repo=repo,
            target_files=[path],
            base_version="main",
            revision_reason="核对候选变更",
            git_diff_text=patch(path, old, new),
            week_key="2026-W48",
        )
        | extra
    )
    return client.post(WB + "/proposals", json=body)


def checked(response):
    assert response.is_success, response.text
    return response.json()


def review(client, proposal, action="approve", **extra):
    return client.post(
        WB + "/proposals/" + proposal["proposal_id"] + "/review",
        json=dict(
            action=action,
            expected_diff_sha256=proposal["diff_sha256"],
            expected_s8a_receipt_id=proposal["s8a_receipt_id"],
        )
        | extra,
    )


def verify(client, *proposals):
    return client.post(
        WB + "/s8b/verify", json={"proposal_ids": [p["proposal_id"] for p in proposals]}
    )


def candidate(client, repos):
    p = checked(manual(client, repos))
    checked(review(client, p))
    return checked(verify(client, p))


def coordinates(receipt):
    return {
        k: receipt[k]
        for k in ("candidate_repo", "candidate_tag", "candidate_commit", "package_root")
    }


def bind(body, receipt):
    candidate_ref = {k: receipt[k] for k in ("generic_skill_sha256", "enterprise_bundle_sha256")}
    return body | {
        "s8b_receipt_id": receipt["receipt_id"],
        "candidate_skill_ref": candidate_ref,
        "candidate_snapshot_id": receipt["candidate_snapshot_id"],
    }


def profile_change(old):
    data = json.loads(old)
    row = data["categories"][1]
    row.update(expected_disposition="must_fix", expected_route="standard_flow")
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
