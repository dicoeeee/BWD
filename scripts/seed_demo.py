"""Seed local fixtures. --reset restores managed main refs, demo rows and demo/ objects."""

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from typing import Any
from urllib.parse import quote, urlsplit

from sqlalchemy import Connection, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from bwd.apps.bootstrap import build_storage
from bwd.domains.collector.facade import SYNC_BA_JOB
from bwd.kernel.db import Base, create_db_engine
from bwd.kernel.digests import compute_lineage_id
from bwd.kernel.models.collector import RoundAttempt, RoundClassification, SyncCursor
from bwd.kernel.settings import ROOT, Settings
from bwd.ports.storage import ObjectStoragePort

REPOSITORIES = {
    "bwd-kb-shared": "kb_repos/bwd-kb-shared",
    "bwd-kb-alpha": "kb_repos/bwd-kb-alpha",
    "bwd-kb-beta": "kb_repos/bwd-kb-beta",
    "mini_skill_repo": "mini_skill_repo",
}
PRODUCTS = ("alpha", "beta", "gamma")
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


def prepare_repo(source: Path, path: Path, reset: bool) -> None:
    if path.exists() and not reset:
        ref = git(
            "--git-dir", path, "show-ref", "--verify", "--quiet", "refs/heads/main", check=False
        )
        if ref.returncode == 0:
            return
        if ref.returncode != 1:
            ref.check_returncode()
    with TemporaryDirectory(dir=path.parent) as staging:
        work = Path(staging) / "work"
        shutil.copytree(source, work, ignore=shutil.ignore_patterns(".DS_Store", "__pycache__"))
        git("init", "--template=", "--initial-branch=main", work)
        git("-C", work, "add", "--all")
        git("-C", work, "commit", "-m", f"Seed {source.name}")
        target = path if path.exists() else Path(staging) / "new.git"
        if target != path:
            git("init", "--bare", "--template=", "--initial-branch=main", target)
            git("--git-dir", target, "config", "bwd.demoManaged", "true")
        git(
            "--git-dir",
            target,
            "fetch",
            "--no-tags",
            "--no-write-fetch-head",
            work,
            "+refs/heads/main:refs/heads/main",
        )
        if target != path:
            target.rename(path)


def check_config(settings: Settings) -> None:
    if settings.adapter_mode != "mock" or settings.adapter_modes["kb_git"] != "local_bare":
        raise ValueError("Demo seed requires mock mode and local bare repositories")
    if settings.local_database() in ("postgres", "template0", "template1", "bwd_migrate_test"):
        raise ValueError("Expected a local demo database")
    if settings.adapter_modes["storage"] != "minio" or urlsplit(
        settings.storage_url
    ).hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Demo seed requires local MinIO")

    root = settings.demo_git_dir.resolve()
    sources = settings.fixtures_dir.resolve()
    if root.is_relative_to(ROOT):
        writable = root.is_relative_to(ROOT / ".local_runtime")
    else:
        writable = any(
            root.is_relative_to(base.resolve()) for base in (Path(gettempdir()), Path("/tmp"))
        )
    if not writable or root.is_relative_to(sources) or sources.is_relative_to(root):
        raise ValueError("Git destination must be inside .local_runtime or temp, outside fixtures")
    for path in sources.rglob("*"):
        if path.name == ".git" or path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"Expected a plain fixture source tree: {path}")
    for name, subpath in REPOSITORIES.items():
        if not (sources / subpath).is_dir():
            raise ValueError(f"Fixture tree missing: {subpath}")
        check_repo(root / f"{name}.git")


def write_row(conn: Connection, name: str, values: dict[str, Any], reset: bool) -> None:
    table = Base.metadata.tables[name]
    for stamp in ("created_at", "updated_at", "last_synced_at"):
        if stamp in table.c:
            values.setdefault(stamp, STAMP)
    stmt = insert(table).values(values)
    keys = list(table.primary_key)
    if reset:
        # Updating in place avoids cascading deletes into data added after seeding.
        updates = {c.name: stmt.excluded[c.name] for c in table.c if not c.primary_key}
        stmt = stmt.on_conflict_do_update(index_elements=keys, set_=updates)
    else:
        stmt = stmt.on_conflict_do_nothing(index_elements=keys)
    conn.execute(stmt)


def seed_product(
    conn: Connection, storage: ObjectStoragePort, bucket: str, source: Path, reset: bool
) -> tuple[int, int]:
    product = source.name
    ba = json.loads((source / "ba.json").read_bytes())
    mr = json.loads((source / "mr.json").read_bytes())
    task = ba["task"]
    task_id = f"demo-{product}"
    if task["healing_task_id"] != task_id or mr["healing_task_id"] != task_id:
        raise ValueError("Expected fixture task and MR to share a demo ID")
    uris = {}
    for file in sorted(source.iterdir()):
        if not file.is_file() or file.name == ".DS_Store":
            continue
        key = f"demo/{product}/{file.name}"
        uri = f"s3://{bucket}/{quote(key)}"
        data = file.read_bytes()
        if not storage.exists(uri) or (reset and storage.get_bytes(uri) != data):
            uri = storage.put_bytes(key, data)
        uris[file.name] = uri
    task["lineage_id"] = compute_lineage_id(product, task_id, task["repo_id"], task["mr_iid"])
    if task["candidate_diff_uri"]:
        task["candidate_diff_uri"] = uris[task["candidate_diff_uri"]]
    write_row(conn, "healing_tasks", task, reset)
    for item in ba["rounds"]:
        item["healing_task_id"] = task_id
        item["artifacts_uris"] = {k: uris[v] for k, v in item["artifacts_uris"].items()}
        write_row(conn, "healing_rounds", item, reset)
        if reset:
            conn.execute(
                delete(RoundClassification).where(
                    RoundClassification.healing_task_id == task_id,
                    RoundClassification.round_no == item["round_no"],
                )
            )
            conn.execute(
                delete(RoundAttempt).where(RoundAttempt.invocation_id == item["invocation_id"])
            )
    mr["click_apply_event"] = ba["click_apply_event"]
    mr["human_net_diff_uri"] = uris[mr["human_net_diff_uri"]]
    for entry in mr["repo_diff_ranges"]:
        entry["diff_uri"] = uris[entry["diff_uri"]]
    write_row(conn, "mr_backfill_events", mr, reset)
    return len(ba["rounds"]), len(uris)


def seed(settings: Settings, reset: bool) -> None:
    check_config(settings)
    root = settings.demo_git_dir.resolve()
    samples = settings.fixtures_dir / "ba_and_mr_samples"
    storage = build_storage(settings)
    patterns = json.loads((samples / "patterns.json").read_bytes())
    engine = create_db_engine(settings)
    rounds = objects = 0
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL search_path = public")
            conn.exec_driver_sql("SELECT pg_advisory_xact_lock(hashtext('bwd:seed'))")
            if reset and settings.adapter_modes["ba"] == "mock":
                # Fixture timestamps stay fixed. Replay BA after resetting the demo rows.
                conn.execute(select(func.pg_advisory_xact_lock(func.hashtext(SYNC_BA_JOB))))
                conn.execute(
                    update(SyncCursor)
                    .where(SyncCursor.job_name == SYNC_BA_JOB)
                    .values(cursor=None, updated_at=func.now())
                )
            for row in patterns:
                if not row["pattern_id"].startswith("PAT-DEMO-"):
                    raise ValueError("Expected a demo pattern ID")
                write_row(conn, "problem_patterns", row, reset)
            for product in PRODUCTS:
                nr, no = seed_product(
                    conn, storage, settings.storage_bucket, samples / product, reset
                )
                rounds += nr
                objects += no
            root.mkdir(parents=True, exist_ok=True)
            for name, subpath in REPOSITORIES.items():
                prepare_repo(settings.fixtures_dir / subpath, root / f"{name}.git", reset)
    finally:
        engine.dispose()
    print(
        f"{'Reset' if reset else 'Seed'} OK: {len(REPOSITORIES)} bare repos, "
        f"{len(PRODUCTS)} tasks, {rounds} rounds, {len(PRODUCTS)} MRs, "
        f"{len(patterns)} patterns, {objects} MinIO objects"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--check-config", action="store_true")
    args = parser.parse_args()
    settings = Settings()
    if args.check_config:
        check_config(settings)
    else:
        seed(settings, args.reset)
