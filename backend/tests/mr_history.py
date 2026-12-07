import subprocess

from bwd.kernel.dtos import RepoCommitRange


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
