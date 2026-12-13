"""Reproducible fixture commits in BWD-managed local bare repositories."""

import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from seed_ownership import collision

STAMP = "2026-12-01T00:00:00Z"


def git(*args: str | Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    # Keep the fixture commit reproducible, independent of the user's Git identity and hooks.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_DATE=STAMP,
        GIT_COMMITTER_DATE=STAMP,
    )
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=BWD Demo",
            "-c",
            "user.email=demo@localhost",
            "-c",
            f"core.hooksPath={os.devnull}",
            *args,
        ],
        check=check,
        capture_output=True,
        text=True,
        env=env,
    )


def check_repo(path: Path) -> None:
    if not path.is_symlink() and not path.exists():
        return
    marker = git("--git-dir", path, "config", "--local", "--get", "bwd.demoManaged", check=False)
    bare = git("--git-dir", path, "rev-parse", "--is-bare-repository", check=False)
    if path.is_symlink() or marker.stdout.strip() != "true" or bare.stdout.strip() != "true":
        raise ValueError(f"Expected a BWD-managed bare demo repository at {path}")
    main = git("--git-dir", path, "symbolic-ref", "--quiet", "refs/heads/main", check=False)
    if main.returncode == 0:
        raise ValueError(f"Demo main must not redirect to another ref: {path}")


def prepare_repo(source: Path, path: Path, reset: bool, *, seed_ref: str = "refs/bwd/seed") -> str:
    with TemporaryDirectory(dir=path.parent) as staging:
        work = Path(staging) / "work"
        shutil.copytree(source, work, ignore=shutil.ignore_patterns(".DS_Store", "__pycache__"))
        if source.name == "enterprise_configs":
            shutil.copyfile(
                source.parent / "eval_inputs/enterprise_output_spec.json",
                work / "enterprise_output_spec.json",
            )
        git("init", "--template=", "--initial-branch=main", work)
        git("-C", work, "add", "--all")
        git("-C", work, "commit", "-m", f"Seed {source.name}")
        sha = git("-C", work, "rev-parse", "HEAD").stdout.strip()
        target = path if path.exists() else Path(staging) / "new.git"
        if target != path:
            git("init", "--bare", "--template=", "--initial-branch=main", target)
            git("--git-dir", target, "config", "bwd.demoManaged", "true")
        main = git(
            "--git-dir",
            target,
            "show-ref",
            "--verify",
            "--quiet",
            "refs/heads/main",
            check=False,
        )
        if main.returncode not in (0, 1):
            main.check_returncode()
        # Pin the fixture tree even when a maintainer has since edited demo main.
        if seed_ref != "refs/bwd/seed":
            symbolic = git("--git-dir", target, "symbolic-ref", "-q", seed_ref, check=False)
            existing = git("--git-dir", target, "rev-parse", "--verify", seed_ref, check=False)
            if symbolic.returncode == 0 or (
                existing.returncode == 0 and existing.stdout.strip() != sha
            ):
                raise collision(seed_ref)
        force = "+" if seed_ref == "refs/bwd/seed" else ""
        refs = [f"{force}refs/heads/main:{seed_ref}"]
        if seed_ref == "refs/bwd/seed" and (reset or main.returncode == 1):
            refs.append("+refs/heads/main:refs/heads/main")
        git(
            "--git-dir",
            target,
            "fetch",
            "--atomic",
            "--no-tags",
            "--no-write-fetch-head",
            work,
            *refs,
        )
        if target != path:
            target.rename(path)
        return sha
