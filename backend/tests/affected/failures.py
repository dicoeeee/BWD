"""Local unresolved failures. Never infer a pass from an absent phase or session."""

import fcntl
import json
import os
from pathlib import Path
from typing import Any

from .changes import git


def branch_key(repo: Path) -> str:
    try:
        return os.fsdecode(git(repo, "symbolic-ref", "-q", "HEAD").rstrip(b"\n"))
    except ValueError:
        sha = git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
        return f"detached:{sha}"


def load(path: Path) -> dict[str, list[str]]:
    try:
        records = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}
    if not isinstance(records, dict) or any(
        not isinstance(ids, list) or not all(isinstance(n, str) for n in ids)
        for ids in records.values()
    ):
        raise ValueError(f"invalid failure state: {path}")
    return records


def record(path: Path, data: dict[str, Any], interrupted: bool) -> None:
    key = data["branch_key"]
    if not key or not data["outcomes"]:
        return
    failed = {n for n, status in data["outcomes"].items() if status == "failed"}
    resolved = {
        n for n in data["retested"] if not interrupted and data["outcomes"].get(n) == "passed"
    }
    if not failed and not resolved:
        return
    # Re-read after acquiring the lock, including keys untouched by this invocation.
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        records = load(path)
        records[key] = sorted((set(records.get(key, [])) - resolved) | failed)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(records, indent=2) + "\n")
        tmp.replace(path)
    data["resolved"] = sorted(resolved)
    data["pending"] = records[key]
