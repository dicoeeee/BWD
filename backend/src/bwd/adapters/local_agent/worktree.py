"""Verify agent edits in a disposable checkout before returning a patch."""

import hashlib
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from bwd.adapters.git import commit_sha, git
from bwd.kernel.dtos import RepoFileRef
from bwd.ports.agent_runtime import AgentDiffResult


def protected_files(root: Path, allowed: list[str]) -> dict[str, tuple[int, bytes]]:
    """Catch permission and metadata edits that Git's source diff cannot report."""
    if set(root.parent.iterdir()) != {root} or root.is_symlink():
        raise ValueError("Unexpected changes outside the disposable checkout")
    if not (root / ".git").is_dir():
        raise ValueError("Agent removed Git metadata")
    result = {}
    permitted = set(allowed)
    for directory, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(directory) / name
            rel = path.relative_to(root).as_posix()
            if path.is_symlink() or (name.lower() == ".git" and rel != ".git"):
                raise ValueError("Unsafe agent worktree entry")
            if path.is_dir():
                continue
            if not path.is_file():
                raise ValueError("Expected a regular worktree file")
            # Staging writes the index and loose objects. Validate staged paths separately.
            if rel in permitted or rel == ".git/index":
                continue
            if re.fullmatch(r"\.git/objects/[0-9a-f]{2}/[0-9a-f]{38}", rel):
                continue
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").digest()
            result[rel] = (path.stat().st_mode, digest)
    return result


@contextmanager
def checkout(source: Path, allowed: list[str]) -> Iterator[Path]:
    source = source.resolve(strict=True)
    if not (source / ".git").exists() or git(
        source, "--no-optional-locks", "status", "--porcelain", "-uno"
    ):
        raise ValueError("Expected a worker-local clean checkout")
    for path in allowed:
        RepoFileRef(repo_id="worktree", path=path)
        if ".git" in path.lower().split("/") or (source / path).resolve() != source / path:
            raise ValueError("Unsafe agent allowlist")
    sha = commit_sha(source, "HEAD")
    with TemporaryDirectory() as tmp:
        tree = Path(tmp).resolve() / "worktree"
        tree.mkdir()
        # Fetch the exact baseline. A linked worktree would share refs with the caller.
        git(tree, "init", "--template=")
        git(tree, "config", "--local", "core.logAllRefUpdates", "false")
        git(tree, "fetch", "--no-write-fetch-head", "--no-tags", "--depth=1", str(source), sha)
        git(tree, "checkout", "--detach", sha)
        yield tree


def _source_snapshot(roots: set[Path], common: Path) -> dict[Path, tuple[int, ...]]:
    # Include untracked and ignored files, the index, HEAD, config and loose/packed refs.
    # lstat avoids following symlinks. POSIX ctime catches writes even with restored mtime.
    pending = list(roots)
    skip = roots | {common / "worktrees"}
    result: dict[Path, tuple[int, ...]] = {}
    while pending:
        path = pending.pop()
        info = path.lstat()
        identity = (info.st_dev, info.st_ino, info.st_mode)
        if stat.S_ISDIR(info.st_mode):
            result[path] = identity
            pending.extend(child for child in path.iterdir() if child not in skip)
        else:
            result[path] = (*identity, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return result


@contextmanager
def guard_source(source: Path) -> Iterator[None]:
    """Pin the caller's Git directories before the agent can rewrite its .git pointer."""
    source = source.resolve(strict=True)
    private = Path(git(source, "rev-parse", "--absolute-git-dir").removesuffix("\n"))
    common = Path(
        git(source, "rev-parse", "--path-format=absolute", "--git-common-dir").removesuffix("\n")
    )
    # A linked checkout has its own HEAD/index and shares refs with the bare repo.
    # Inspect only its private worktree metadata, never sibling worktrees.
    roots = {source, private, common}
    before = _source_snapshot(roots, common)
    try:
        yield
    finally:
        try:
            after = _source_snapshot(roots, common)
        except OSError as error:
            raise ValueError("Cannot verify source repository after agent execution") from error
        if before != after:
            raise ValueError("The source worktree or Git metadata changed during agent execution")


def _changed(tree: Path, index: Path | None = None) -> set[str]:
    raw = git(tree, "diff", "--cached", "--no-renames", "--name-only", "-z", "HEAD", index=index)
    return set(raw.split("\0")) - {""}


def collect_diff(
    tree: Path, baseline: str, allowed: list[str], reported: list[str]
) -> AgentDiffResult:
    if commit_sha(tree, "HEAD") != baseline:
        raise ValueError("Agent changed HEAD")
    if not _changed(tree).issubset(allowed):
        raise ValueError("Agent staged changes outside allowed_paths")
    # A fresh index catches ignored / untracked files and ignores agent-set index flags.
    with TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        git(tree, "read-tree", baseline, index=index)
        git(tree, "add", "--all", "--force", "--", ".", index=index)
        actual = _changed(tree, index)
        if not actual.issubset(allowed) or actual != set(reported):
            raise ValueError("Agent edits violate allowed_paths or its reported file set")
        diff = git(
            tree,
            "diff",
            "--cached",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--binary",
            baseline,
            index=index,
        )
    return AgentDiffResult(diff_text=diff, modified_files=tuple(sorted(actual)))
