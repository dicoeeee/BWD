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

from seed_eval import seed_eval
from seed_gate import seed_gate
from seed_workbench import seed_workbench
from sqlalchemy import Connection, delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from bwd.apps.bootstrap import (
    build_collector,
    build_evaluation,
    build_kb,
    build_storage,
    build_workbench,
    demo_history_tasks,
)
from bwd.domains.collector.facade import SYNC_BA_JOB, SYNC_MR_JOB, Collector
from bwd.domains.workbench.facade import WORKBENCH_LOCK
from bwd.kernel.db import Base, create_db_engine
from bwd.kernel.digests import compute_lineage_id
from bwd.kernel.models.collector import (
    HealingRound,
    HealingTask,
    MrBackfillEvent,
    RoundAttempt,
    RoundClassification,
    SyncCursor,
)
from bwd.kernel.models.kb import KbSnapshot, KbSnapshotBlob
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


def prepare_repo(source: Path, path: Path, reset: bool) -> str:
    with TemporaryDirectory(dir=path.parent) as staging:
        work = Path(staging) / "work"
        shutil.copytree(source, work, ignore=shutil.ignore_patterns(".DS_Store", "__pycache__"))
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
        refs = ["+refs/heads/main:refs/bwd/seed"]
        if reset or main.returncode == 1:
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


def check_config(settings: Settings) -> None:
    if settings.adapter_mode != "mock" or settings.adapter_modes["kb_git"] != "local_bare":
        raise ValueError("Demo seed requires mock mode and local bare repositories")
    if any(settings.adapter_modes[port] != "mock" for port in ("ba", "code_host")):
        raise ValueError("Demo collector replay requires mock BA and Code Host")
    if settings.adapter_modes["eval_service"] != "mock":
        raise ValueError("Demo dataset requires the local mock evaluation service")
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


def write_row(conn: Connection, name: str, values: dict[str, Any], reset: bool) -> bool:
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
    return conn.execute(stmt.returning(keys[0])).first() is not None


def seed_product(
    conn: Connection, storage: ObjectStoragePort, bucket: str, source: Path, reset: bool
) -> int:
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
    wrote_task = write_row(conn, "healing_tasks", task, reset)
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
    if wrote_task:
        # The raw MR and its BA receipt belong to the same fixture revision.
        mr["click_apply_event"] = ba["click_apply_event"]
        mr["human_net_diff_uri"] = uris[mr["human_net_diff_uri"]]
        for entry in mr["repo_diff_ranges"]:
            entry["diff_uri"] = uris[entry["diff_uri"]]
        write_row(conn, "mr_backfill_events", mr, reset)
    return len(uris)


def seed_history(db: Session, collector: Collector, task_ids: dict[str, bool], reset: bool) -> None:
    existing = set(
        db.scalars(
            select(HealingTask.healing_task_id).where(HealingTask.healing_task_id.in_(task_ids))
        )
    )
    if reset and existing:
        # Restore just the seed-owned snapshots, including derived facts from prior runs.
        db.execute(
            update(HealingTask)
            .where(HealingTask.healing_task_id.in_(existing))
            .values(ba_updated_at=None, signal_tags=[], post_adoption_label="N/A")
        )
    for key, hit in task_ids.items():
        if reset or key not in existing:
            collector.replay_task(db, key, rule_hit=hit)
        else:
            collector.refresh_archived_task(db, key, refresh_signals=False, rule_hit=hit)
    db.flush()


def collector_counts(db: Session, keys: list[str]) -> tuple[int, int, list[int]]:
    week = func.date_trunc("week", func.timezone("UTC", HealingTask.task_started_at))
    weeks = db.scalars(
        select(func.count())
        .select_from(HealingTask)
        .where(HealingTask.healing_task_id.in_(keys))
        .group_by(week)
        .order_by(week)
    )
    rounds = db.execute(
        select(func.count()).select_from(HealingRound).where(HealingRound.healing_task_id.in_(keys))
    ).scalar_one()
    mrs = db.execute(
        select(func.count())
        .select_from(MrBackfillEvent)
        .where(MrBackfillEvent.healing_task_id.in_(keys))
    ).scalar_one()
    return rounds, mrs, list(weeks)


def seed(settings: Settings, reset: bool) -> None:
    check_config(settings)
    root = settings.demo_git_dir.resolve()
    samples = settings.fixtures_dir / "ba_and_mr_samples"
    storage = build_storage(settings)
    patterns = json.loads((samples / "patterns.json").read_bytes())
    patterns.extend(json.loads((settings.fixtures_dir / "workbench_patterns.json").read_bytes()))
    engine = create_db_engine(settings)
    objects = 0
    history = demo_history_tasks(settings)
    collector = build_collector(settings, engine=engine)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL search_path = public")
            conn.exec_driver_sql("SELECT pg_advisory_xact_lock(hashtext('bwd:seed'))")
            for job in (WORKBENCH_LOCK, SYNC_BA_JOB, SYNC_MR_JOB):
                conn.execute(select(func.pg_advisory_xact_lock(func.hashtext(job))))
            if reset:
                # Fixture timestamps stay fixed. Replay BA after resetting the demo rows.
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
                objects += seed_product(
                    conn, storage, settings.storage_bucket, samples / product, reset
                )
            originals = [f"demo-{product}" for product in PRODUCTS]
            with Session(conn) as db, db.begin():
                seed_history(db, collector, history, reset)
                for key in originals:
                    task = db.get_one(HealingTask, key)
                    refresh_signals = reset or (
                        not task.signal_tags and task.post_adoption_label == "N/A"
                    )
                    collector.refresh_archived_task(db, key, refresh_signals=refresh_signals)
                keys = [*history, *originals]
                rounds, mrs, weeks = collector_counts(db, keys)
                board = build_workbench(
                    settings.model_copy(update={"agent_runtime_adapter": "stub"}), engine=engine
                )
                demo_patterns = {row["pattern_id"] for row in patterns}
                seed_workbench(db, board, keys, demo_patterns, reset=reset)
            root.mkdir(parents=True, exist_ok=True)
            commits = {}
            for name, subpath in REPOSITORIES.items():
                sha = prepare_repo(settings.fixtures_dir / subpath, root / f"{name}.git", reset)
                if subpath.startswith("kb_repos/"):
                    commits[name] = sha
            snapshot = build_kb(settings, engine=engine).build(
                commits, preserve_confirmed_base=not reset
            )
            # Bootstrap only the first local demo release. Subsequent seeds preserve the active one.
            conn.execute(
                update(KbSnapshot)
                .where(
                    KbSnapshot.snapshot_id == snapshot.snapshot_id,
                    ~exists().where(KbSnapshot.is_active_release.is_(True)),
                )
                .values(is_active_release=True, snapshot_type="released")
            )
            distribution = conn.execute(
                select(KbSnapshotBlob.node_type, func.count())
                .where(KbSnapshotBlob.snapshot_id == snapshot.snapshot_id)
                .group_by(KbSnapshotBlob.node_type).order_by(KbSnapshotBlob.node_type)
            )
            counts = {row[0]: row[1] for row in distribution}
            evaluation = build_evaluation(settings, engine=engine)
            size = seed_eval(
                evaluation.service, storage, settings.fixtures_dir,
                settings.eval_cross_scenario_tag, reset=reset,
            )
            gate = seed_gate(
                evaluation, settings.fixtures_dir, reset_connection=conn if reset else None
            )
    finally:
        engine.dispose()
    print(
        f"{'Reset' if reset else 'Seed'} OK: {len(REPOSITORIES)} bare repos, "
        f"{sum(weeks)} collector tasks, {rounds} rounds, {mrs} MRs, "
        f"{len(weeks)} UTC weeks {weeks}, {len(patterns)} patterns, "
        f"{objects} original fixture objects plus archived collector evidence; "
        f"ready KB snapshot {snapshot.snapshot_id}, {len(commits)} repositories, "
        f"{sum(counts.values())} members {counts}; ds-v1.0: {size} frozen eval samples; {gate}"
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
