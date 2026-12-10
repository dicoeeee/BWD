"""Private detached checkouts for S7/S8. Commits never move a source branch."""

import subprocess
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from bwd.adapters.git import commit_sha, git, git_bytes
from bwd.kernel.errors import GitConflictError, NotFoundError


def enterprise_baseline(skill: Path, pin: str, enterprise: Path, enterprise_ref: str) -> str:
    """A verified package owns its enterprise tree, including modes and deleted files."""
    try:
        pin = commit_sha(skill, pin)
        if not git(skill, "ls-tree", pin, "--", "bundle"):
            return commit_sha(enterprise, enterprise_ref)
        subtree = git(skill, "rev-parse", "--verify", pin + ":bundle/enterprise").strip()
        if git(skill, "cat-file", "-t", subtree).strip() != "tree":
            raise GitConflictError("Verified package is missing its enterprise tree")
        # Project a package from either the old or new tag format into an editable Git base.
        # Canonical commit bytes make this ref stable across requests, workers and GC.
        ref = "refs/bwd/enterprise-trees/" + subtree
        if git(enterprise, "for-each-ref", "--format=%(refname)", ref).strip() == ref:
            existing = commit_sha(enterprise, ref)
            if git(enterprise, "rev-parse", existing + "^{tree}").strip() != subtree:
                raise GitConflictError("Invalid stored enterprise baseline")
            return existing
        pack = git_bytes(
            skill, "pack-objects", "--stdout", "--revs", data=(subtree + "\n").encode()
        )
        git_bytes(enterprise, "index-pack", "--stdin", data=pack)
        identity = "BWD <bwd@localhost> 0 +0000"
        commit = git(
            enterprise,
            "hash-object",
            "-t",
            "commit",
            "-w",
            "--stdin",
            data=(
                f"tree {subtree}\nauthor {identity}\ncommitter {identity}\n"
                "\nVerified enterprise tree\n"
            ),
        ).strip()
        git(enterprise, "update-ref", ref, commit)
        return commit
    except subprocess.CalledProcessError as exc:
        raise NotFoundError(
            "Cannot resolve the verified enterprise configuration baseline"
        ) from exc


@contextmanager
def detached(repo: Path, ref: str) -> Iterator[Path]:
    sha = commit_sha(repo, ref)
    with TemporaryDirectory() as tmp:
        tree = Path(tmp).resolve() / "checkout"
        git(repo, "worktree", "add", "--quiet", "--detach", str(tree), sha)
        try:
            yield tree
        finally:
            git(repo, "worktree", "remove", "--force", str(tree))


def commit_files(tree: Path, paths: Sequence[str], message: str) -> str:
    git(tree, "add", "--", *paths)
    if git(tree, "diff", "--cached", "--name-only", "--", *paths):
        git(tree, "commit", "--quiet", "-m", message)
    return commit_sha(tree, "HEAD")


def apply_diff(tree: Path, diff: str, allowed: Sequence[str]) -> str:
    try:
        git(tree, "apply", "--index", "--whitespace=nowarn", "-", data=diff)
        actual = git(tree, "diff", "--cached", "--no-renames", "--name-only", "-z").split("\0")
        if set(actual) - {""} != set(allowed):
            raise GitConflictError("Diff does not match the declared target files")
        for path in allowed:
            dest = tree / path
            if dest.resolve() != dest or (dest.exists() and not dest.is_file()):
                raise GitConflictError("Diff requires a regular repository file")
        git(tree, "commit", "--quiet", "-m", "Apply reviewed workbench changes")
        return commit_sha(tree, "HEAD")
    except subprocess.CalledProcessError as exc:
        raise GitConflictError("Diff conflicts with the pinned file contents") from exc
