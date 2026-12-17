import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

from bwd.kernel.errors import GitConflictError, NotFoundError


@pytest.fixture
def repo(tmp_path, ports):
    tree = tmp_path / "source"
    tree.mkdir()
    (tree / "doc.md").write_text("old\n")
    (tree / ".DS_Store").touch()

    def git(*args):
        return subprocess.check_output(["git", "-C", tree, *args], text=True).strip()

    git("init", "-q", "-b", "main")
    git("add", "-f", ".")
    git(
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@localhost",
        "commit",
        "--no-gpg-sign",
        "-qm",
        "initial",
    )
    for name in ("one", "two"):
        git("clone", "--bare", tree, tmp_path / f"{name}.git")
    return ports.kb_git, git("rev-parse", "HEAD")


def test_edit_checkout_tag_promotion_and_diff(repo):
    api, base = repo
    assert api.clone_or_fetch("one").is_dir()
    tree = api.checkout_clean_worktree("one", "main")
    (tree / "other").touch()
    files = api.list_tracked_files_sha(tree)
    assert set(files) == {"doc.md"}
    edit = api.commit_candidate_edit("one", "topic/fix", "doc.md", "new\n", files["doc.md"], "edit")
    clean = api.checkout_clean_worktree("one", edit.commit_sha)
    assert not (clean / "other").exists()
    assert api.list_tracked_files_sha(clean)["doc.md"] == edit.blob_sha
    assert (tree / "doc.md").read_text() == "old\n"
    with pytest.raises(GitConflictError):
        api.commit_candidate_edit("one", "topic/fix", "doc.md", "stale", files["doc.md"], "edit")
    assert "+new" in api.diff_between_commits("one", "doc.md", base, edit.commit_sha)
    tag = api.create_immutable_tag("one", "topic/fix", "v1", "tested")
    assert tag.commit_sha == edit.commit_sha
    with pytest.raises(GitConflictError):
        api.create_immutable_tag("one", "main", "v1", "moved")
    assert (api.checkout_clean_worktree("one", "v1") / "doc.md").read_text() == "new\n"
    pr = api.create_promotion_pr("one", "two", "topic/fix", "Promote", "review")
    assert pr.pr_id and pr.source_commit_sha == edit.commit_sha
    assert (api.checkout_clean_worktree("two", "main") / "doc.md").read_text() == "old\n"


def test_concurrent_create_only_one_wins(repo):
    api, _ = repo

    def create(content):
        try:
            return api.commit_candidate_edit("one", "new", "sub/file", content, None, "add")
        except GitConflictError:
            return None

    with ThreadPoolExecutor(2) as pool:
        assert sum(result is not None for result in pool.map(create, ["a", "b"])) == 1


def test_missing_repo_and_unsafe_edit(repo):
    api, _ = repo
    with pytest.raises(NotFoundError):
        api.clone_or_fetch("missing")
    for path in ["../escape", ".git/config", "/etc/file"]:
        with pytest.raises(ValueError):
            api.commit_candidate_edit("one", "new", path, "x", None, "add")


def test_pinned_tree_and_validated_candidate_base(repo):
    api, base = repo
    tree = api.read_tree("one", base)
    assert set(tree) == {"doc.md"}
    assert tree["doc.md"].content == b"old\n"
    assert api.resolve_commit("one", "main") == base
    with pytest.raises(NotFoundError):
        api.read_tree("one", "main")
    # The target file is untouched, but another edit invalidated the admitted tree.
    edit = api.commit_candidate_edit("one", "candidate/ci", "other.md", "other", None, "other")
    with pytest.raises(GitConflictError):
        api.commit_candidate_edit(
            "one",
            "candidate/ci",
            "doc.md",
            "new",
            tree["doc.md"].blob_sha,
            "edit",
            expected_base_commit=base,
        )
    with pytest.raises(GitConflictError):
        api.create_promotion_pr(
            "one", "two", "candidate/ci", "review", "review", expected_head_sha=base
        )
    assert api.resolve_commit("one", "candidate/ci") == edit.commit_sha
    assert api.read_tree("one", base) == tree


def test_last_file_change_uses_pinned_history_and_literal_path(repo):
    api, base = repo
    path = "notes/file[1].md"
    message = "Review 42\n\nSource revision 3"
    writer = api.commit_candidate_edit("one", "candidate/wiki", path, "draft", None, message)
    other = api.commit_candidate_edit("one", writer.branch, "notes/file1.md", "other", None, "note")
    new = api.commit_candidate_edit("one", writer.branch, path, "update", writer.blob_sha, "next")
    assert api.last_file_change("one", base, path) is None
    change = api.last_file_change("one", other.commit_sha, path)
    assert (change.commit_sha, change.message) == (writer.commit_sha, message)
    assert api.last_file_change("one", new.commit_sha, path).commit_sha == new.commit_sha
    with pytest.raises(NotFoundError):
        api.last_file_change("one", writer.branch, path)


def test_new_same_repo_branch_pins_non_main_commit_without_weakening_cas(repo):
    api, main = repo
    online = api.commit_candidate_edit("one", "candidate/wiki", "wiki.md", "doc", None, "wiki")
    blob = api.read_tree("one", main)["doc.md"].blob_sha
    args = ("one", "candidate/disable-once", "doc.md", "off", blob, "disable")
    with pytest.raises(GitConflictError):
        api.commit_candidate_edit(*args, expected_base_commit=online.commit_sha)
    edit = api.commit_candidate_edit(
        *args, expected_base_commit=online.commit_sha, base_repo_id="one"
    )
    assert api.resolve_commit("one", edit.commit_sha + "^") == online.commit_sha
    with pytest.raises(GitConflictError):
        api.commit_candidate_edit(
            "one", edit.branch, "another.md", "extra", None, "collision",
            expected_base_commit=edit.commit_sha, base_repo_id="one",
        )
    assert api.resolve_commit("one", edit.branch) == edit.commit_sha


def test_each_candidate_resolution_checks_repo_and_live_commit_in_one_call(repo, monkeypatch):
    api, base = repo
    bare = api.clone_or_fetch("one")
    calls = []
    run = subprocess.run

    def record(args, **kwargs):
        calls.append(args)
        return run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", record)
    assert api.resolve_commit("one", "main") == base
    assert len(calls) == 1
    with pytest.raises(NotFoundError):
        api.resolve_commit("one", "missing")
    run(["git", "-C", bare, "config", "core.bare", "false"], check=True)
    with pytest.raises(ValueError, match="bare"):
        api.resolve_commit("one", "main")
