import os
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from minio import Minio
from sqlalchemy.orm import Session

from bwd.apps.bootstrap import build_auth, build_collector
from bwd.domains.collector.facade import DetailFilter
from bwd.kernel.models.collector import HealingRound, HealingTask, MrBackfillEvent
from bwd.kernel.settings import ROOT, Settings


@pytest.fixture
def demo_targets(db_factory, monkeypatch):
    settings = Settings()
    endpoint = urlsplit(settings.storage_url)
    assert endpoint.hostname in ("localhost", "127.0.0.1", "::1")
    client = Minio(
        endpoint.netloc,
        access_key=settings.storage_access_key.get_secret_value(),
        secret_key=settings.storage_secret_key.get_secret_value(),
        secure=endpoint.scheme == "https",
        region=settings.storage_region,
    )
    bucket = f"bwd-test-{uuid4().hex}"
    with db_factory() as engine:
        with engine.connect() as conn:
            config = Config(ROOT / "backend/alembic.ini")
            config.attributes["connection"] = conn
            command.upgrade(config, "head")
        monkeypatch.setenv("BWD_DATABASE_URL", engine.url.render_as_string(hide_password=False))
        monkeypatch.setenv("BWD_STORAGE_BUCKET", bucket)
        client.make_bucket(bucket)
        try:
            yield engine, client, bucket
        finally:
            for item in client.list_objects(bucket, recursive=True):
                client.remove_object(bucket, item.object_name)
            client.remove_bucket(bucket)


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


def test_repeat_seed_and_reset_touch_only_managed_main(tmp_path: Path, demo_targets) -> None:
    engine, client, bucket = demo_targets
    run_seed(tmp_path).check_returncode()
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "bwd-kb-alpha.git",
        "bwd-kb-beta.git",
        "bwd-kb-shared.git",
        "mini_skill_repo.git",
    ]
    git = ["git", "--git-dir", str(tmp_path / "bwd-kb-shared.git")]

    def call(*args: str, data: str = "") -> str:
        return subprocess.check_output([*git, *args], input=data, text=True).strip()

    original = call("rev-parse", "main")
    assert "relations/cross_links.yaml" in call("ls-tree", "-r", "--name-only", "main")
    assert (
        call("show", "main:relations/cross_links.yaml")
        == (ROOT / "fixtures/kb_repos/bwd-kb-shared/relations/cross_links.yaml").read_text().strip()
    )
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
    with engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO sync_cursors (job_name,cursor) VALUES ('keep','v1')")
        conn.exec_driver_sql("UPDATE healing_tasks SET skill_version='custom'")
    client.put_object(bucket, "keep", BytesIO(b"untouched"), 9)
    key = "demo/beta/candidate.diff"
    before = client.stat_object(bucket, key)
    client.put_object(bucket, key, BytesIO(b"edit"), 4)
    run_seed(tmp_path).check_returncode()
    assert call("rev-parse", "main") == commit
    with engine.connect() as conn:
        assert (
            conn.exec_driver_sql("SELECT DISTINCT skill_version FROM healing_tasks").scalar_one()
            == "custom"
        )
    assert client.stat_object(bucket, key).size == 4
    run_seed(tmp_path, "--reset").check_returncode()
    assert call("rev-parse", "keep") == commit
    assert call("rev-parse", "main") == original
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT cursor FROM sync_cursors").scalar_one() == "v1"
        roots = conn.exec_driver_sql("SELECT product_id,skill_version FROM healing_tasks").all()
        assert sorted(roots) == [("alpha", "demo-1"), ("beta", "demo-1"), ("gamma", "demo-1")]
        assert conn.exec_driver_sql("SELECT count(*) FROM healing_rounds").scalar_one() == 4
        assert conn.exec_driver_sql("SELECT count(*) FROM mr_backfill_events").scalar_one() == 3
        assert (
            conn.exec_driver_sql("SELECT count(*) FROM legacy_eval.eval_samples").scalar_one() == 0
        )
        assert (
            conn.exec_driver_sql(
                "SELECT candidate_diff_uri FROM healing_tasks WHERE product_id='beta'"
            ).scalar_one()
            == f"s3://{bucket}/{key}"
        )
    assert client.stat_object(bucket, key).etag == before.etag
    assert client.stat_object(bucket, "keep").size == 9
    for path in (ROOT / "fixtures/ba_and_mr_samples").glob("*/*"):
        if path.name == ".DS_Store":
            continue
        response = client.get_object(bucket, f"demo/{path.parent.name}/{path.name}")
        try:
            assert response.read() == path.read_bytes()
        finally:
            response.close()
            response.release_conn()


def test_reset_refuses_unmanaged_repo(tmp_path: Path) -> None:
    unmanaged = tmp_path / "bwd-kb-shared.git"
    subprocess.run(["git", "init", "--quiet", "--bare", unmanaged], check=True)
    result = run_seed(tmp_path, "--reset")
    assert result.returncode != 0
    assert "Expected a BWD-managed bare demo repository" in result.stderr
    assert (unmanaged / "HEAD").is_file()


def test_sync_after_seed_uses_ba_even_at_identical_timestamp(tmp_path, demo_targets):
    engine, _, bucket = demo_targets
    run_seed(tmp_path).check_returncode()
    with Session(engine) as db:
        seed = db.get(HealingTask, "demo-alpha")
        stamp = seed.ba_updated_at
        assert seed.outer_final_status == "failed"
        assert db.get(HealingRound, ("demo-alpha", 2)).outer_verify_status == "failed"
        seed.signal_tags = ["LOCAL_PASS_OUTER_FAIL"]
        db.commit()
    collector = build_collector(Settings(), engine=engine)
    assert collector.sync_ba() == 5
    assert collector.sync_ba() == 0
    with Session(engine) as db:
        task = db.get(HealingTask, "demo-alpha")
        assert task.ba_updated_at == stamp and task.outer_final_status == "success"
        assert task.signal_tags == ["LOCAL_PASS_OUTER_FAIL"]
        first = db.get(HealingRound, ("demo-alpha", 1))
        second = db.get(HealingRound, ("demo-alpha", 2))
        assert first.agent_report_outcome == "local_verified"
        assert first.outer_verify_status == "failed"
        assert second.outer_verify_status == "success" and second.report_missing
        assert second.agent_report_outcome is None
        assert task.diff_extract_status == "failed_missing"
        assert db.get(MrBackfillEvent, "demo-alpha").human_net_diff_uri.endswith("human.diff")
        beta = db.get(HealingTask, "demo-beta")
        assert beta.candidate_diff_uri.startswith(f"s3://{bucket}/collector/")
    caller = build_auth(Settings()).resolve_caller({"X-BWD-User": "beta"})
    detail = collector.get_task(caller, "demo-beta", DetailFilter(artifact="candidate_diff"))
    assert detail.mr_backfill.mr_ref == "beta-web!42"
    assert detail.artifact_preview.text == (
        ROOT / "fixtures/ba_and_mr_samples/beta/candidate.diff"
    ).read_text()
    run_seed(tmp_path, "--reset").check_returncode()
    with engine.connect() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT count(*) FROM round_classifications "
                "WHERE healing_task_id IN ('demo-alpha', 'demo-beta', 'demo-gamma')"
            ).scalar_one()
            == 0
        )
        assert (
            conn.exec_driver_sql(
                "SELECT count(*) FROM round_attempts "
                "WHERE invocation_id IN ('demo-alpha-1', 'demo-alpha-2', 'demo-beta-1', "
                "'demo-gamma-1')"
            ).scalar_one()
            == 0
        )
    assert collector.sync_ba() == 5
    with Session(engine) as db:
        assert db.get(HealingTask, "demo-alpha").outer_final_status == "success"
        assert db.get(HealingRound, ("demo-alpha", 1)).parsed_report_sections["5"]


def test_seed_refuses_redirected_main(tmp_path: Path) -> None:
    repo = tmp_path / "bwd-kb-shared.git"
    subprocess.run(["git", "init", "--quiet", "--bare", repo], check=True)
    git = ["git", "--git-dir", repo]
    subprocess.run([*git, "config", "bwd.demoManaged", "true"], check=True)
    subprocess.run([*git, "symbolic-ref", "refs/heads/main", "refs/heads/keep"], check=True)
    assert run_seed(tmp_path, "--check-config").returncode != 0


def test_demo_config_rejects_enterprise_before_writes(tmp_path: Path) -> None:
    result = run_seed(tmp_path, "--check-config", mode="enterprise")
    assert result.returncode != 0
    assert "requires mock mode" in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_no_init_under_fixtures_even_through_a_symlink(tmp_path: Path) -> None:
    link = tmp_path / "redirect"
    link.symlink_to(ROOT / "fixtures", target_is_directory=True)
    result = run_seed(link, "--check-config")
    assert result.returncode != 0
    assert ".local_runtime" in result.stderr


@pytest.mark.parametrize(
    "setting,value",
    [
        ("BWD_STORAGE_ADAPTER", "s3"),
        ("BWD_STORAGE_ENDPOINT", "https://s3.example.invalid"),
        ("BWD_DATABASE_URL", "postgresql://pg.example.invalid/bwd"),
        ("BWD_DATABASE_URL", "postgresql://127.0.0.1/bwd_migrate_test"),
    ],
)
def test_seed_rejects_non_demo_targets(monkeypatch, tmp_path: Path, setting, value) -> None:
    monkeypatch.setenv(setting, value)
    assert run_seed(tmp_path, "--check-config").returncode != 0
    assert list(tmp_path.iterdir()) == []
