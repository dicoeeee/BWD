"""Prepare the mock demo's bare repositories. The schema/fixtures ticket adds their contents."""

import argparse
import errno
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from bwd.kernel.settings import Settings

REPOSITORIES = ("bwd-kb-shared", "bwd-kb-alpha", "bwd-kb-beta")


def prepare_repo(path: Path, reset: bool) -> None:
    git = ["git", "--git-dir", str(path)]
    if not path.exists():
        # Publish a fully initialized repo, including its ownership marker, in one rename.
        with TemporaryDirectory(dir=path.parent) as staging:
            new = Path(staging) / path.name
            subprocess.run(
                ["git", "init", "--quiet", "--bare", "--initial-branch=main", new], check=True
            )
            subprocess.run(
                ["git", "--git-dir", new, "config", "bwd.demoManaged", "true"], check=True
            )
            try:
                new.rename(path)
            except OSError as error:
                if error.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                    raise
    managed = subprocess.run(
        [*git, "config", "--local", "--get", "bwd.demoManaged"], capture_output=True, text=True
    )
    if managed.stdout.strip() != "true" or path.is_symlink():
        raise ValueError(f"Expected a BWD-managed bare demo repository at {path}")
    if reset:
        # The scaffold's initial main is unborn. Other refs and the working DB are preserved.
        subprocess.run([*git, "update-ref", "-d", "refs/heads/main"], check=True)


def check_config(settings: Settings) -> None:
    if settings.adapter_mode != "mock" or settings.adapter_modes["kb_git"] != "local_bare":
        raise ValueError("Demo seed requires mock mode and local bare repositories")


def seed(settings: Settings, reset: bool) -> None:
    root = settings.demo_git_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    for name in REPOSITORIES:
        prepare_repo(root / f"{name}.git", reset)
    print(
        f"Prepared {len(REPOSITORIES)} local bare repositories in {root}. "
        "Ticket 01 has no business fixtures."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--check-config", action="store_true")
    args = parser.parse_args()
    settings = Settings()
    check_config(settings)
    if not args.check_config:
        seed(settings, args.reset)
