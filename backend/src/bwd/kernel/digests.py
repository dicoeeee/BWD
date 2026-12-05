"""Canonical identifiers and the file manifest shared by S8, eval and release."""

import hashlib
import re
import stat
import subprocess
from collections.abc import Iterator
from pathlib import Path

RESERVED_PREFIXES = frozenset({"pat", "vocab", "shared"})
_ID = r"[\w-][\w.-]*"
_SCOPE = re.compile(rf"internal-public|product:{_ID}|project:{_ID}/{_ID}")
_EXCLUDED = {".git", ".DS_Store"}


def _package_paths(root: Path) -> Iterator[Path]:
    for path in root.iterdir():
        if path.name in _EXCLUDED:
            continue
        if not path.is_symlink() and path.is_dir():
            yield from _package_paths(path)
        else:
            yield path


def _tree_paths(root: Path) -> Iterator[Path]:
    for parent in (root, *root.parents):
        git = parent / ".git"
        if git.is_file() or (git / "HEAD").is_file():
            tracked = subprocess.check_output(
                ["git", "-C", root, "ls-files", "--cached", "-z", "--", "."]
            )
            # A build directory can sit inside a larger checkout without
            # being a tracked subtree of it (e.g. .local_runtime/bundle).
            if not tracked and root != parent:
                break
            for name in tracked.decode("utf-8").split("\0"):
                if name and _EXCLUDED.isdisjoint(Path(name).parts):
                    yield root / name
            return
    yield from _package_paths(root)


def compute_tree_digest(root: str | Path, *, packaged: bool = False) -> str:
    """Hash tracked files or a plain tree. Set packaged for mixed tracked/untracked bundles."""
    base = Path(root).resolve(strict=True)
    if not base.is_dir():
        raise NotADirectoryError(base)
    paths = _package_paths(base) if packaged else _tree_paths(base)
    manifest = hashlib.sha256()
    for path in sorted(paths, key=lambda p: p.relative_to(base).as_posix()):
        relative = path.relative_to(base).as_posix()
        mode = path.lstat().st_mode
        if not stat.S_ISREG(mode) or path.resolve() != path:
            raise ValueError(f"Expected a regular file in the tree: {relative}")
        if "\n" in relative or "\t" in relative:
            raise ValueError("Manifest paths cannot contain tabs or newlines")
        with path.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        manifest.update(f"{relative}\t{stat.S_IMODE(mode):o}\t{digest}\n".encode())
    return manifest.hexdigest()


def compute_lineage_id(
    product_id: str,
    healing_task_id: str,
    repo_id: str | None = None,
    mr_iid: str | None = None,
    error_fingerprint: str | None = None,
) -> str:
    """Use the MR first, then an already normalized fingerprint, then the task itself."""
    if repo_id and mr_iid:
        key = f"mr|{product_id}|{repo_id}|{mr_iid}"
    elif error_fingerprint and error_fingerprint.strip():
        key = f"fp|{product_id}|{error_fingerprint.strip()}"
    else:
        return f"lin_unk_{healing_task_id}"
    return "lin_" + hashlib.sha256(key.encode()).hexdigest()[:12]


def validate_repo_id(repo_id: str) -> str:
    if repo_id in RESERVED_PREFIXES or not re.fullmatch(_ID, repo_id):
        raise ValueError(f"Invalid KB repository identifier: {repo_id!r}")
    return repo_id


def parse_node_ref(node_ref: str) -> tuple[str, str]:
    prefix, separator, local_id = node_ref.partition(":")
    if not separator or not local_id or any(char.isspace() for char in local_id):
        raise ValueError(f"Invalid node reference: {node_ref!r}")
    if prefix not in RESERVED_PREFIXES:
        validate_repo_id(prefix)
    return prefix, local_id


def validate_access_scope(scope: str | None) -> str:
    if scope is None or not _SCOPE.fullmatch(scope):
        raise ValueError(f"Invalid access scope: {scope!r}")
    return scope
