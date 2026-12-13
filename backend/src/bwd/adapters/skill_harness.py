"""Local offline harness CLI shared by mini_fixture and real_repo."""

import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from bwd.adapters.git import git
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.skills import SkillView, check_tree_path
from bwd.ports.kb_git import KbGitPort
from bwd.ports.skill_harness import DEFAULT_EVAL_DIR, DEFAULT_SKILL_DIR, S8HarnessRawResult


def check_skill_paths(config: SkillView, git: KbGitPort, allowed_repos: set[str]) -> None:
    repos = {config.git_repo_id}
    if config.enterprise_repo_id:
        repos.add(config.enterprise_repo_id)
    if not repos <= allowed_repos:
        raise ConflictError("Repository is outside the configured Skill allowlist")
    paths_by_ref = {config.verified_ref: [config.skill_dir]}
    if config.eval_dir and config.sealed_evidence_path:
        paths_by_ref.setdefault(config.verified_eval_ref or config.verified_ref, []).extend(
            [config.eval_dir, config.sealed_evidence_path]
        )
    try:
        if config.enterprise_repo_id and config.verified_enterprise_ref:
            git.resolve_commit(config.enterprise_repo_id, config.verified_enterprise_ref)
        for ref, paths in paths_by_ref.items():
            pin = git.resolve_commit(config.git_repo_id, ref)
            with git.open_worktree(config.git_repo_id, pin) as root:
                for path in paths:
                    check_tree_path(root, path)
    except (NotFoundError, ValueError) as exc:
        raise ConflictError(str(exc)) from exc


def run_suite(
    worktree: Path,
    sealed: Path,
    output: Path,
    args: tuple[str, ...] = (),
    runtime_config: Mapping[str, str] | None = None,
    *,
    skill_dir: str = DEFAULT_SKILL_DIR,
    eval_dir: str = DEFAULT_EVAL_DIR,
) -> S8HarnessRawResult:
    root = worktree.resolve(strict=True)
    if output.exists() or output.is_symlink():
        raise FileExistsError("Isolation requires a new output directory")
    if (root / ".git").exists() and git(root, "status", "--porcelain", "--untracked-files=no"):
        raise ValueError("Expected a clean Skill checkout")
    check_tree_path(root, skill_dir)
    check_tree_path(root, eval_dir)
    skill = root / skill_dir
    entrypoint = root / eval_dir / "eval.py"
    if not entrypoint.is_file():
        raise ValueError("Configured evaluation suite requires eval.py")
    expected = compute_tree_digest(skill)
    stages = {
        "catalog": ["catalog"],
        "check": ["check"],
        "isolation": ["check", "--suite", "isolation", "--output", str(output.resolve())],
        "regression": ["regression", "--source", str(sealed.resolve())],
    }
    summary: dict[str, Any] = {}
    catalog_code = 0

    def failure(error: str, *, drift: bool = False) -> S8HarnessRawResult:
        return S8HarnessRawResult(
            passed=False,
            generic_skill_sha256=expected,
            catalog_exit_code=catalog_code,
            drift_detected=drift,
            blocking_error=error,
            check_summary_json=summary,
        )

    for stage, command in stages.items():
        proc = subprocess.run(
            [sys.executable, str(entrypoint), *command, *args],
            cwd=root,
            env=os.environ | dict(runtime_config or {}),
            capture_output=True,
            text=True,
            check=False,
        )
        if stage == "catalog":
            catalog_code = proc.returncode
        if proc.returncode:
            message = proc.stderr.strip() or proc.stdout.strip()
            drift = stage == "catalog" and bool(
                re.search(
                    r"^(?:[^\n]*: error: )?requirement sources changed(?:\s*:|$)",
                    message,
                    re.IGNORECASE | re.MULTILINE,
                )
            )
            return failure(f"{stage}: {message or proc.returncode}", drift=drift)
        try:
            result = json.loads(proc.stdout)
        except ValueError:
            return failure(f"{stage}: invalid JSON")
        if not isinstance(result, dict) or not result:
            return failure(f"{stage}: missing result")
        summary[stage] = result
        if result.get("status") in ("failed", "incomplete") or result.get("failed"):
            return failure(f"{stage}: reported failure")
        if stage == "isolation":
            runtime = output / "runtime-identity.json"
            if "live_agent" not in result and runtime.is_file():
                result["live_agent"] = json.loads(runtime.read_bytes()).get("live_agent")
            if not output.is_dir() or result.get("live_agent") != "not_run":
                return failure("isolation: missing offline evidence")

    generic_skill_sha256 = summary["regression"].get("skill_sha256")
    if generic_skill_sha256 != expected or compute_tree_digest(skill) != expected:
        return failure("regression: Skill digest mismatch")
    return S8HarnessRawResult(
        passed=True,
        generic_skill_sha256=generic_skill_sha256,
        catalog_exit_code=catalog_code,
        check_summary_json=summary,
    )
