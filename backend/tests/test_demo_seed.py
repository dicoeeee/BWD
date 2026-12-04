import os
import subprocess
import sys
from pathlib import Path

from bwd.kernel.settings import ROOT


def run_seed(tmp_path: Path, *args: str, mode: str = "mock") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, ROOT / "scripts/seed_demo.py", *args],
        env={
            **os.environ,
            "BWD_DEMO_GIT_DIR": str(tmp_path),
            "BWD_ADAPTER_MODE": mode,
            "BWD_KB_GIT_ADAPTER": "local_bare",
        },
        capture_output=True,
        text=True,
    )


def test_repeat_seed_and_reset_touch_only_managed_main(tmp_path: Path) -> None:
    run_seed(tmp_path).check_returncode()
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "bwd-kb-alpha.git",
        "bwd-kb-beta.git",
        "bwd-kb-shared.git",
    ]
    git = ["git", "--git-dir", str(tmp_path / "bwd-kb-shared.git")]

    def call(*args: str, data: str = "") -> str:
        return subprocess.check_output([*git, *args], input=data, text=True).strip()

    tree = call("mktree")
    commit = call(
        "-c",
        "user.name=BWD",
        "-c",
        "user.email=test@localhost",
        "-c",
        "commit.gpgSign=false",
        "commit-tree",
        tree,
        "-m",
        "demo",
    )
    call("update-ref", "refs/heads/main", commit)
    call("update-ref", "refs/heads/keep", commit)
    run_seed(tmp_path).check_returncode()
    assert call("rev-parse", "main") == commit
    run_seed(tmp_path, "--reset").check_returncode()
    assert call("for-each-ref", "--format=%(refname)") == "refs/heads/keep"


def test_reset_refuses_unmanaged_repo(tmp_path: Path) -> None:
    unmanaged = tmp_path / "bwd-kb-shared.git"
    subprocess.run(["git", "init", "--quiet", "--bare", unmanaged], check=True)
    result = run_seed(tmp_path, "--reset")
    assert result.returncode != 0
    assert "Expected a BWD-managed bare demo repository" in result.stderr
    assert (unmanaged / "HEAD").is_file()


def test_demo_config_rejects_enterprise_before_writes(tmp_path: Path) -> None:
    result = run_seed(tmp_path, "--check-config", mode="enterprise")
    assert result.returncode != 0
    assert "requires mock mode" in result.stderr
    assert list(tmp_path.iterdir()) == []
