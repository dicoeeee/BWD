"""Local host-side capture for real-worktree verification. Store only controlled source evidence."""

import hashlib
import json
import os
import stat
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

from bwd.kernel.dtos import RepoFileRef
from bwd.ports.storage import ObjectStoragePort


def _raise_walk_error(error: OSError) -> None:
    raise error


def capture(
    storage: ObjectStoragePort,
    repos: Mapping[str, Path],
    excluded_dirs: Sequence[str] = (),
) -> str:
    snapshots = []
    for repo_id, root in sorted(repos.items()):
        # Literal, root-relative exclusions are supplied by host configuration, never by the agent.
        excluded = {RepoFileRef(repo_id=repo_id, path=d).path for d in excluded_dirs}
        paths = [".", *(f":(top,exclude,literal){d}" for d in sorted(excluded))]

        def git(*args: str, cwd: Path = root) -> bytes:
            return subprocess.check_output(["git", "-C", str(cwd), *args])

        fingerprints = {}
        modes = {}
        for directory, dirs, files in root.walk(on_error=_raise_walk_error):
            relative = directory.relative_to(root)
            dirs[:] = [d for d in dirs if d != ".git" and (relative / d).as_posix() not in excluded]
            for name in files:
                rel = (relative / name).as_posix()
                if name == ".git" or rel in excluded:
                    continue
                path = directory / name
                mode = path.lstat().st_mode
                if stat.S_ISLNK(mode):
                    data = os.fsencode(os.readlink(path))
                elif stat.S_ISREG(mode):
                    data = path.read_bytes()
                else:
                    continue
                fingerprints[rel] = hashlib.sha256(data).hexdigest()
                modes[rel] = mode
        snapshots.append(
            dict(
                repo_id=repo_id,
                head=git("rev-parse", "HEAD").decode().strip(),
                index_digest=hashlib.sha256(
                    git("ls-files", "--stage", "-z", "--", *paths)
                ).hexdigest(),
                status_porcelain=git("status", "--porcelain=v1", "-z", "-uall", "--", *paths)
                .decode()
                .split("\0")[:-1],
                diff_head=hashlib.sha256(
                    git("diff", "--no-ext-diff", "--binary", "HEAD", "--", *paths)
                ).hexdigest(),
                source_fingerprints=fingerprints,
                source_modes=modes,
            )
        )
    data = json.dumps({"repos": snapshots}, sort_keys=True).encode()
    return storage.put_bytes(f"legacy_eval/evidence/{hashlib.sha256(data).hexdigest()}.json", data)
