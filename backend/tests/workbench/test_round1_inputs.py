import pytest
from rework11_fixtures import new_file, publish_files, reviewer, s8_repos, snapshot
from s8_fixtures import ENTERPRISE, GENERIC, GUIDE, NOTE, WB, checked, manual, review, verify
from sqlalchemy.orm import Session

from bwd.adapters.git import git
from bwd.kernel.models import KbSnapshot, S8CheckReceipt, Skill, SyncCursor

__all__ = ["reviewer", "s8_repos"]


def test_enterprise_head_after_approval_cannot_enter_package(reviewer, s8_repos, engine):
    base = s8_repos.host.resolve_commit(ENTERPRISE, "refs/bwd/seed")
    proposal = manual(reviewer, s8_repos, NOTE, repo=GENERIC, change=lambda s: s + "\n")
    p = checked(proposal)
    approval = review(reviewer, p)
    checked(approval)
    floating = publish_files(s8_repos, {GUIDE: "valid but unapproved\n"})
    result = verify(reviewer, p)
    candidate = checked(result)
    with s8_repos.host.open_worktree(GENERIC, candidate["candidate_tag"]) as tree:
        content = (tree / "bundle/enterprise" / GUIDE).read_text()
    assert content == (s8_repos.host.read_tree(ENTERPRISE, base)[GUIDE].content.decode())
    with Session(engine) as db:
        for rid in (p["s8a_receipt_id"], candidate["receipt_id"]):
            assert (
                db.get_one(S8CheckReceipt, rid).verified_baseline_json["verified_enterprise_commit"]
                == base
            )
    stale = checked(manual(reviewer, s8_repos))
    assert stale["status"] == "s8a_blocked"
    snapshot(
        "enterprise-pin",
        proposal,
        approval,
        result,
        baseline=base,
        floating=floating,
        packaged=content,
    )


def test_previous_candidate_preserves_enterprise_on_generic_only_change(reviewer, s8_repos, engine):
    p = checked(manual(reviewer, s8_repos))
    checked(review(reviewer, p))
    first = checked(verify(reviewer, p))
    tag = first["candidate_tag"]
    ref = "refs/bwd/released"
    git(s8_repos.root / (GENERIC + ".git"), "update-ref", ref, tag)
    with Session(engine) as db, db.begin():
        db.get_one(Skill, "ci-self-healing").verified_ref = ref
    p = checked(
        manual(reviewer, s8_repos, NOTE, repo=GENERIC, base_version=tag, change=lambda s: s + "\n")
    )
    checked(review(reviewer, p))
    result = verify(reviewer, p)
    second = checked(result)
    configs = checked(reviewer.get(WB + "/configs"))
    old, new = [s8_repos.host.read_tree(GENERIC, c["candidate_commit"]) for c in (first, second)]
    path = "bundle/enterprise/" + GUIDE
    assert old[path] == new[path]
    config = next(c for c in configs if c["target_repo"] == ENTERPRISE and c["path"] == GUIDE)
    assert config["content"].encode() == new[path].content
    assert s8_repos.host.read_tree(ENTERPRISE, config["base_version"])[GUIDE] == new[path]
    snapshot("previous-tag", result, previous=first, enterprise_blob=new[path].blob_sha)


def test_approved_pin_cannot_be_replaced_by_another_verified_enterprise_ref(reviewer, s8_repos):
    p = checked(manual(reviewer, s8_repos, NOTE, repo=GENERIC, change=lambda s: s + "\n"))
    checked(review(reviewer, p))
    publish_files(s8_repos, {GUIDE: "new verified baseline\n"}, verified=True)
    assert verify(reviewer, p).status_code == 409


@pytest.mark.parametrize("name", ["guard.bash", "guard"])
def test_generic_all_text_extensions_checked(reviewer, name):
    path = "skills/ci-self-healing/scripts/" + name
    p = checked(new_file(reviewer, GENERIC, path, "#!/bin/bash\n# MR-only\n"))
    assert p["status"] == "s8a_blocked" and "MR-only" in p["blocking_error"]


def test_merged_extensionless_text_rechecked(reviewer, monkeypatch):
    from bwd.domains.workbench._internal import s8_checks

    # Replay a legacy approval that used the old suffix-limited S8a scanner.
    with monkeypatch.context() as legacy:
        legacy.setattr(s8_checks, "check_generic", lambda *args, **kwargs: None)
        p = checked(new_file(reviewer, GENERIC, "skills/ci-self-healing/verify", "# MR-only\n"))
        checked(review(reviewer, p))
    result = verify(reviewer, p)
    assert result.status_code == 409 and "MR-only" in result.json()["message"]


def test_first_kb_candidate_does_not_become_confirmed_base(reviewer, s8_repos, engine):
    repo = "bwd-kb-alpha"
    file = s8_repos.file(repo, "KNW-0001").relative_to(s8_repos.root / repo).as_posix()
    with Session(engine) as db:
        assert db.get(SyncCursor, "kb.compose") is None
    p = checked(manual(reviewer, s8_repos, file, repo=repo))
    checked(review(reviewer, p))
    kb_result = verify(reviewer, p)
    first = checked(kb_result)
    p = checked(manual(reviewer, s8_repos))
    checked(review(reviewer, p))
    config_result = verify(reviewer, p)
    second = checked(config_result)
    assert second["candidate_snapshot_id"] != first["candidate_snapshot_id"]
    with Session(engine) as db:
        base = db.get_one(KbSnapshot, second["candidate_snapshot_id"]).repo_commits
        assert base[repo]["commit_sha"] == s8_repos.host.resolve_commit(repo, "main")
    snapshot("fresh-kb", kb_result, config_result, verified_kb=base)


def test_configs_skip_unrelated_files_and_check_project_scope(reviewer, s8_repos):
    publish_files(
        s8_repos,
        {
            "README.md": "hello\n",
            "projects/alpha/core/notes.txt": "notes\n",
            "projects/alpha/core/" + GUIDE: "core source\n",
        },
        verified=True,
    )
    resp = reviewer.get(WB + "/configs", headers={"x-bwd-user": "alpha"})
    rows = checked(resp)
    visible = {item["path"] for item in rows if item["target_repo"] == ENTERPRISE}
    assert "projects/alpha/core/" + GUIDE in visible
    assert "projects/beta/web/" + GUIDE not in visible and GUIDE in visible
    assert not {"README.md", "projects/alpha/core/notes.txt"} & visible
    snapshot("configs-visible", resp)


def test_byte_limit_applies_to_packaged_skill(reviewer, s8_repos, monkeypatch):
    from bwd.domains.workbench._internal import s8_checks

    p = checked(manual(reviewer, s8_repos))
    checked(review(reviewer, p))
    assemble = s8_checks.assemble

    def oversized(*args, **kwargs):
        bundle = assemble(*args, **kwargs)
        with (bundle / "SKILL.md").open("a") as entry:
            entry.write("增长" * 100)
        return bundle

    monkeypatch.setattr(s8_checks, "assemble", oversized)
    result = verify(reviewer, p)
    assert result.status_code == 409 and "3%" in result.json()["message"]


def test_generic_scans_multibyte_text_without_a_suffix(tmp_path):
    from bwd.domains.workbench._internal import s8_checks

    skill = tmp_path / s8_checks.SKILL
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("入口。")
    (skill / "check").write_bytes("仅适用于 MR".encode("gb18030"))
    with pytest.raises(ValueError, match="MR-only"):
        s8_checks.check_generic(tmp_path, tmp_path)
