"""Private detached checkouts for S7/S8. Commits never move a source branch."""

import subprocess
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from bwd.adapters.git import commit_sha, git, git_bytes
from bwd.kernel.errors import GitConflictError, NotFoundError
from bwd.kernel.skills import relative_path

_BUNDLE_TRAILERS = (
    "%(trailers:key=BWD-Skill-Id,valueonly)%x00"
    "%(trailers:key=BWD-Skill-Dir,valueonly)%x00"
    "%(trailers:key=BWD-Enterprise-Repo,valueonly)"
)


def _tree_entries(
    repo: Path, commit: str, prefix: str, *, skip: str | None = None
) -> dict[str, tuple[str, str, str]]:
    lead = relative_path(prefix) + "/"
    entries: dict[str, tuple[str, str, str]] = {}
    for entry in git(repo, "ls-tree", "-rz", commit, "--", lead[:-1]).split("\0"):
        if not entry:
            continue
        header, path = entry.split("\t", 1)
        if not path.startswith(lead):
            continue
        rel = path[len(lead) :]
        parts = rel.split("/")
        if ".DS_Store" in parts or (skip is not None and parts[0] == skip):
            continue
        mode, kind, oid = header.split()
        entries[rel] = (mode, kind, oid)
    return entries


def _bundle_owned(
    skill: Path,
    pin: str,
    *,
    skill_id: str | None,
    skill_dir: str | None,
    enterprise_repo: str | None,
) -> bool:
    normalized_dir = relative_path(skill_dir) if skill_dir is not None else None
    raw = git(skill, "log", "-1", "--format=" + _BUNDLE_TRAILERS, pin, "--", "bundle")
    parts = raw.split("\0")
    if len(parts) == 3:
        owner_id, owner_dir, owner_enterprise = (p.strip() or None for p in parts)
        if (
            (skill_id is not None and owner_id is not None and owner_id != skill_id)
            or (
                normalized_dir is not None and owner_dir is not None and owner_dir != normalized_dir
            )
            or (
                enterprise_repo is not None
                and owner_enterprise is not None
                and owner_enterprise != enterprise_repo
            )
        ):
            return False
    if normalized_dir is not None:
        expected = _tree_entries(skill, pin, normalized_dir)
        actual = _tree_entries(skill, pin, "bundle", skip="enterprise")
        if not expected or actual != expected:
            return False
    return True


def enterprise_baseline(
    skill: Path,
    pin: str,
    enterprise: Path,
    enterprise_ref: str,
    *,
    skill_id: str | None = None,
    skill_dir: str | None = None,
    enterprise_repo: str | None = None,
) -> str:
    """A verified package owns its enterprise tree, including modes and deleted files."""
    try:
        pin = commit_sha(skill, pin)
        if not git(skill, "ls-tree", pin, "--", "bundle") or not _bundle_owned(
            skill,
            pin,
            skill_id=skill_id,
            skill_dir=skill_dir,
            enterprise_repo=enterprise_repo,
        ):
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
