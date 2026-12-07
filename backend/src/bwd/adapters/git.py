"""Local Git commands independent of the worker's identity, hooks and index."""

import os
import subprocess
from pathlib import Path


def git_bytes(
    repo: Path, *args: str, data: bytes | None = None, index: Path | None = None
) -> bytes:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_LITERAL_PATHSPECS="1")
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    result = subprocess.run(
        [
            "git",
            "-C",
            repo,
            "-c",
            "user.name=BWD",
            "-c",
            "user.email=bwd@localhost",
            "-c",
            f"core.hooksPath={os.devnull}",
            "-c",
            "core.fsmonitor=false",
            *args,
        ],
        env=env,
        capture_output=True,
        check=True,
        input=data,
    )
    return result.stdout


def git(repo: Path, *args: str, data: str | None = None, index: Path | None = None) -> str:
    return git_bytes(
        repo, *args, data=None if data is None else data.encode(), index=index
    ).decode()


def commit_sha(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").strip()
