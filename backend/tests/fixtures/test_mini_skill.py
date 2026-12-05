from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.settings import ROOT


@pytest.fixture(scope="module")
def mini(tmp_path_factory: pytest.TempPathFactory) -> Path:
    repo = tmp_path_factory.mktemp("checkout") / "mini"
    shutil.copytree(ROOT / "fixtures/mini_skill_repo", repo)
    subprocess.run(["git", "init", "-q", repo], check=True)
    subprocess.run(["git", "-C", repo, "add", "."], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            repo,
            "-c",
            "user.name=BWD",
            "-c",
            "user.email=bwd@localhost",
            "commit",
            "--no-gpg-sign",
            "-qm",
            "fixture",
        ],
        check=True,
    )
    return repo


def run(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "evals/ci-self-healing/eval.py", *args],
        cwd=repo,
        capture_output=True,
        text=True,
    )


def test_catalog_check_isolation_regression_under_one_second(mini: Path, tmp_path: Path) -> None:
    skill = mini / "skills/ci-self-healing"
    (skill / ".DS_Store").write_bytes(b"desktop")
    output = tmp_path / "isolation"
    start = time.monotonic()
    suite = [
        run(mini, "catalog"),
        run(mini, "check"),
        run(mini, "check", "--suite", "isolation", "--output", str(output)),
        run(mini, "regression", "--source", "evals/ci-self-healing/sealed"),
    ]
    elapsed = time.monotonic() - start
    for result in suite:
        assert result.returncode == 0, result.stderr
    assert elapsed < 1
    print(f"mini_skill_repo: catalog + check + isolation + regression = {elapsed:.3f}s")
    assert json.loads(suite[0].stdout)["cases"] > 0
    assert json.loads(suite[1].stdout)["failed"] == 0
    assert json.loads(suite[2].stdout)["live_agent"] == "not_run"
    assert (output / "result.json").is_file()
    assert json.loads(suite[3].stdout)["skill_sha256"] == compute_tree_digest(skill)
    assert run(mini, "check", "--suite", "isolation", "--output", str(output)).returncode != 0
    assert run(mini, "regression", "--source", str(tmp_path / "missing")).returncode != 0


@pytest.mark.parametrize(
    "command,mode,drift",
    [
        ("catalog", "drift", True),
        ("catalog", "catalog_error", False),
        ("check", "check_fail", False),
    ],
)
def test_distinguish_drift_from_errors(mini: Path, command: str, mode: str, drift: bool) -> None:
    result = run(mini, command, "--mode", mode)
    assert result.returncode != 0
    assert ("requirement sources changed" in result.stderr) is drift


def test_catalog_detects_real_requirement_edits(mini: Path) -> None:
    requirement = mini / "skills/ci-self-healing/references/verification.md"
    original = requirement.read_bytes()
    try:
        requirement.write_bytes(original + b"changed\n")
        failed = run(mini, "catalog")
        assert failed.returncode != 0
        assert "requirement sources changed" in failed.stderr
        assert requirement.name in failed.stderr
    finally:
        requirement.write_bytes(original)
