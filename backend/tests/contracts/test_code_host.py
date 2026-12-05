import subprocess
from datetime import timedelta

import pytest

from bwd.kernel.dtos import RepoCommitRange, RepoFileRef
from bwd.kernel.errors import NotFoundError
from bwd.ports.code_host import MrLifecycleSnapshot


def build_mr(path, green):
    path.mkdir()

    def git(*args):
        return subprocess.check_output(
            [
                "git",
                "-C",
                path,
                "-c",
                "user.name=test",
                "-c",
                "user.email=test@localhost",
                "-c",
                "commit.gpgSign=false",
                *args,
            ],
            text=True,
        ).strip()

    git("init", "-q", "-b", "main")
    (path / "pom.xml").write_text("broken\n")
    git("add", ".")
    git("commit", "-m", path.name)
    failed = git("rev-parse", "HEAD")
    git("checkout", "-b", "fix")
    (path / "pom.xml").write_text(path.name + "\n")
    git("commit", "-am", "fix")
    head = git("rev-parse", "HEAD")
    if green:
        (path / "after-green").touch()
        git("add", ".")
        git("commit", "-m", "later source change")
    source_tip = git("rev-parse", "HEAD")
    git("checkout", "main")
    (path / "other").touch()
    git("add", ".")
    git("commit", "-m", "unrelated")
    git("merge", "--no-edit", "fix")
    assert "other" in git("diff", "--name-only", failed, "HEAD")
    return RepoCommitRange(
        repo_id=path.name,
        failed_sha=failed,
        green_sha=head if green else None,
        source_head_sha=source_tip,
        merged_sha=git("rev-parse", "HEAD"),
    )


def test_per_repo_green_or_source_head_excludes_target(ports, register_mr, tmp_path):
    api = ports.code_host
    ranges = (build_mr(tmp_path / "a", True), build_mr(tmp_path / "b", False))
    register_mr(
        MrLifecycleSnapshot(repo_id="a", mr_iid="42", mr_state="merged", repo_ranges=ranges),
        {r.repo_id: tmp_path / r.repo_id for r in ranges},
    )
    snapshot = api.get_mr_lifecycle("a", "42")
    assert len(snapshot.repo_ranges) == 2
    for r in snapshot.repo_ranges:
        diff = api.compute_commit_diff(r.repo_id, r.failed_sha, r.green_sha or r.source_head_sha)
        assert diff.modified_files == (RepoFileRef(repo_id=r.repo_id, path="pom.xml"),)
        assert "other" not in diff.diff_text and f"+{r.repo_id}\n" in diff.diff_text
        assert "after-green" not in diff.diff_text
        with pytest.raises(NotFoundError):
            api.compute_commit_diff(r.repo_id, r.failed_sha, r.merged_sha)


def test_anti_02_delayed_merge_and_three_diff_scenarios(ports):
    api = ports.code_host

    def human(repo, iid):
        (r,) = api.get_mr_lifecycle(repo, iid).repo_ranges
        return api.compute_commit_diff(repo, r.failed_sha, r.green_sha or r.source_head_sha)

    alpha = ports.ba.get_task_bundle("demo-alpha")
    life = api.get_mr_lifecycle("alpha-core", "42")
    assert (life.merged_at - alpha.task.task_finished_at).days > 7
    modified = human("alpha-core", "42").diff_text
    candidate = ports.ba.fetch_artifact_bytes(alpha.rounds[0].artifact_refs["candidate_diff"])
    assert "testRelease" in modified and b"testRelease" not in candidate
    manual = ports.ba.get_task_bundle("manual-beta")
    assert not manual.click_apply_event
    assert human("beta-web", manual.task.mr_iid).diff_text.encode() == (
        ports.ba.fetch_artifact_bytes(manual.task.candidate_diff_uri)
    )
    replaced = ports.ba.get_task_bundle("replaced-beta")
    assert not replaced.click_apply_event
    assert "package.json" not in human("beta-web", replaced.task.mr_iid).diff_text
    assert api.get_mr_lifecycle("beta-web", "42") != life
    with pytest.raises(NotFoundError):
        api.get_mr_lifecycle("unknown", "42")


def test_lifecycle_changes_remain_repo_scoped(ports, register_mr):
    api = ports.code_host
    merged = api.get_mr_lifecycle("alpha-core", "42")
    beta = api.get_mr_lifecycle("beta-web", "42")
    for state in ["open", "closed"]:
        register_mr(
            MrLifecycleSnapshot(repo_id="alpha-core", mr_iid="42", mr_state=state, repo_ranges=()),
            {},
        )
        assert api.get_mr_lifecycle("alpha-core", "42").mr_state == state
    register_mr(merged, {})
    assert api.get_mr_lifecycle("alpha-core", "42") == merged
    reverted = merged.model_copy(
        update={"reverted_event": True, "reverted_at": merged.merged_at + timedelta(days=1)}
    )
    register_mr(reverted, {})
    assert api.get_mr_lifecycle("alpha-core", "42") == reverted
    assert api.get_mr_lifecycle("beta-web", "42") == beta
