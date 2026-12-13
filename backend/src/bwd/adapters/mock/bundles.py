"""Check the packaged tree, including executable bits, independent of archive format."""

import shutil
import stat
import tarfile
import zipfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import IO

from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.skills import check_tree_path
from bwd.ports.kb_git import KbGitPort


def tagged_digest(git: KbGitPort, repo: str, commit: str, package_root: str) -> str:
    with git.open_worktree(repo, commit) as tree:
        check_tree_path(tree, package_root)
        return compute_tree_digest(tree / package_root, packaged=True)


def _write(root: Path, name: str, mode: int, stream: IO[bytes]) -> None:
    rel = PurePosixPath(name)
    if rel.is_absolute() or ".." in rel.parts or "\\" in name:
        raise ValueError("Unsafe bundle path")
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as dst:
        shutil.copyfileobj(stream, dst)
    target.chmod(mode & 0o777)


def bundle_digest(package: Path) -> str:
    if package.is_dir():
        return compute_tree_digest(package, packaged=True)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        if zipfile.is_zipfile(package):
            with zipfile.ZipFile(package) as archive:
                for info in archive.infolist():
                    mode = info.external_attr >> 16
                    if info.is_dir():
                        continue
                    if stat.S_IFMT(mode) not in (0, stat.S_IFREG):
                        raise ValueError("Expected a regular bundle file")
                    with archive.open(info) as src:
                        _write(root, info.filename, mode or 0o644, src)
        else:
            with tarfile.open(package) as tar:
                for item in tar:
                    if item.isdir():
                        continue
                    if not item.isfile():
                        raise ValueError("Expected a regular bundle file")
                    stream = tar.extractfile(item)
                    if stream is None:
                        raise ValueError("Missing bundle member")
                    with stream:
                        _write(root, item.name, item.mode, stream)
        return compute_tree_digest(root, packaged=True)
