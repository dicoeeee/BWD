import subprocess
from pathlib import Path

import pytest
from seed_fixtures import assert_seed_replays_and_restores, configure_seed_copy, run_seed
from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.apps.bootstrap import (
    build_auth,
    build_code_host,
    build_collector,
    build_storage,
    demo_history_tasks,
)
from bwd.domains.collector.facade import Collector, DetailFilter
from bwd.kernel.models.collector import HealingRound, HealingTask, MrBackfillEvent
from bwd.kernel.settings import ROOT, Settings
from bwd.ports.code_host import MrLifecycleSnapshot


def test_repeat_seed_and_reset_touch_only_managed_main(
    tmp_path: Path, demo_targets, monkeypatch
) -> None:
    assert_seed_replays_and_restores(tmp_path, demo_targets, monkeypatch)


def test_reset_refuses_unmanaged_repo(tmp_path: Path) -> None:
    unmanaged = tmp_path / "bwd-kb-shared.git"
    subprocess.run(["git", "init", "--quiet", "--bare", unmanaged], check=True)
    result = run_seed(tmp_path, "--reset")
    assert result.returncode != 0
    assert "Expected a BWD-managed bare demo repository" in result.stderr
    assert (unmanaged / "HEAD").is_file()


def test_seed_completes_partial_history_without_overwriting_archived_fields(
    tmp_path, demo_targets, monkeypatch
):
    engine, _, _ = demo_targets
    # Each 13-record week includes a real rule hit and begins with a click adoption.
    repos = configure_seed_copy(tmp_path, monkeypatch, weekly_volume=[13, 13])
    settings = Settings()
    history = demo_history_tasks(settings)
    mr_only = next(k for k, hit in history.items() if not hit)
    hit_only, both = [k for k, hit in history.items() if hit][:2]
    collector = build_collector(settings, engine=engine)
    with Session(engine) as db, db.begin():
        for key in (mr_only, hit_only, both):
            collector.replay_task(db, key)
            task = db.get_one(HealingTask, key)
            task.skill_version = "locally-edited"
            task.signal_tags = [*task.signal_tags, "MANIFEST_ERROR"]
            if key != hit_only:
                db.delete(db.get_one(MrBackfillEvent, key))
        hit_synced_at = db.get_one(MrBackfillEvent, hit_only).last_synced_at
        expected_label = db.get_one(HealingTask, both).post_adoption_label
        db.get_one(HealingTask, both).post_adoption_label = "N/A"
        db.get_one(HealingTask, mr_only).post_adoption_label = "SUSPECTED_HUMAN_MODIFIED"

    for _ in range(2):
        run_seed(repos).check_returncode()
        with Session(engine) as db:
            for key in (mr_only, hit_only, both):
                task = db.get_one(HealingTask, key)
                assert (
                    task.skill_version == "locally-edited" and "MANIFEST_ERROR" in task.signal_tags
                )
                assert task.signal_tags.count("FAKE_FIX_RULE_TRIGGERED") == int(history[key])
                if history[key]:
                    assert "SINGLE_ROUND_CLEAN_PASS" not in task.signal_tags
                assert db.get_one(MrBackfillEvent, key).human_net_diff_uri
            assert db.get_one(MrBackfillEvent, hit_only).last_synced_at == hit_synced_at
            assert db.get_one(HealingTask, mr_only).post_adoption_label == "ACCEPTED_CLICK"
            assert db.get_one(MrBackfillEvent, mr_only).diff_similarity_score == 1.0
            assert db.get_one(HealingTask, both).post_adoption_label == expected_label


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
    assert collector.sync_ba() == 365
    assert collector.sync_ba() == 0
    with Session(engine) as db:
        task = db.get(HealingTask, "demo-alpha")
        assert task.ba_updated_at == stamp and task.outer_final_status == "success"
        assert set(task.signal_tags) == {
            "LOCAL_PASS_OUTER_FAIL@round1",
            "TIMEOUT_SUCCESS",
            "MULTI_ROUND_SUCCESS",
            "MANIFEST_ERROR",
        }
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
    assert (
        detail.artifact_preview.text
        == (ROOT / "fixtures/ba_and_mr_samples/beta/candidate.diff").read_text()
    )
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
    assert collector.sync_ba() == 365
    with Session(engine) as db:
        assert db.get(HealingTask, "demo-alpha").outer_final_status == "success"
        assert db.get(HealingRound, ("demo-alpha", 1)).parsed_report_sections["5"]


def test_seed_after_ba_reconciles_adoption_and_preserves_task_fields(
    tmp_path, demo_targets, monkeypatch
):
    engine, _, _ = demo_targets
    monkeypatch.setenv("BWD_DEMO_GIT_DIR", str(tmp_path / "repos"))
    collector = build_collector(Settings(), engine=engine)
    assert collector.sync_ba() > 0
    key = "demo-beta"
    with Session(engine) as db, db.begin():
        beta = db.get_one(HealingTask, key)
        assert beta.signal_tags == ["SINGLE_ROUND_CLEAN_PASS"] and beta.post_adoption_label == "N/A"
        assert db.get(MrBackfillEvent, key) is None
        beta.skill_version = "locally-edited"
        beta.signal_tags = [*beta.signal_tags, "MANIFEST_ERROR"]
        candidate_uri = beta.candidate_diff_uri

    def seed_and_read():
        subprocess.run(["make", "seed"], cwd=ROOT, check=True, capture_output=True)
        with Session(engine) as db:
            beta = db.get_one(HealingTask, key)
            mr = db.get_one(MrBackfillEvent, key)
            assert beta.skill_version == "locally-edited"
            assert beta.candidate_diff_uri == candidate_uri
            assert beta.signal_tags == ["SINGLE_ROUND_CLEAN_PASS", "MANIFEST_ERROR"]
            for other in ("demo-alpha", "demo-gamma"):
                assert db.get_one(HealingTask, other).post_adoption_label == "N/A"
                assert db.get_one(MrBackfillEvent, other).diff_similarity_score is None
            return beta.post_adoption_label, mr.diff_similarity_score, mr.last_synced_at

    assert seed_and_read()[:2] == ("ACCEPTED_CLICK", 1.0)
    history = demo_history_tasks(Settings())
    with Session(engine) as db:
        archived = db.scalars(
            select(MrBackfillEvent.healing_task_id).where(
                MrBackfillEvent.healing_task_id.in_(history)
            )
        )
        hits = db.scalars(
            select(HealingTask.healing_task_id).where(
                HealingTask.healing_task_id.in_(history),
                HealingTask.signal_tags.contains(["FAKE_FIX_RULE_TRIGGERED"]),
            )
        )
        assert set(archived) == set(history) and len(history) == 360
        assert (
            set(hits) == {key for key, hit in history.items() if hit}
            and sum(history.values()) == 14
        )

    with Session(engine) as db, db.begin():
        db.get_one(HealingTask, key).post_adoption_label = "SUSPECTED_HUMAN_MODIFIED"
        db.delete(db.get_one(MrBackfillEvent, key))
    assert seed_and_read()[:2] == ("ACCEPTED_CLICK", 1.0)

    with Session(engine) as db, db.begin():
        db.get_one(MrBackfillEvent, key).diff_similarity_score = None
    assert seed_and_read()[:2] == ("ACCEPTED_CLICK", 1.0)

    with Session(engine) as db, db.begin():
        db.get_one(MrBackfillEvent, key).diff_similarity_score = 0.25
    complete = seed_and_read()
    assert complete[:2] == ("ACCEPTED_CLICK", 1.0)
    assert seed_and_read() == complete


def test_seed_and_backfill_observe_complete_open_to_merged_snapshots(
    no_history_seed, demo_targets, ba
):
    engine, _, _ = demo_targets
    settings = Settings()
    fixtures = settings.fixtures_dir
    host, storage = build_code_host(settings), build_storage(settings)
    collector = Collector(engine, ba, storage, host)
    merged = host.get_mr_lifecycle("beta-web", "42")
    host.register(
        MrLifecycleSnapshot(repo_id="beta-web", mr_iid="42", mr_state="open", repo_ranges=()), {}
    )
    collector.sync_ba()
    collector.sync_mr_backfill()
    with Session(engine) as db:
        mr = db.get_one(MrBackfillEvent, "demo-beta")
        assert mr.mr_state == "open" and mr.merged_at is None
        assert mr.failed_commit_sha is mr.green_commit_sha is mr.merged_commit_sha is None
        assert (
            mr.human_net_diff_uri is None and mr.repo_diff_ranges == mr.human_modified_files == []
        )
        assert db.get_one(HealingTask, "demo-beta").post_adoption_label == "NO_FOLLOWUP"
        assert mr.diff_similarity_score is None

    host.register(merged, {})
    subprocess.run(["make", "seed"], cwd=ROOT, check=True, capture_output=True)

    def assert_merged():
        with Session(engine) as db:
            mr = db.get_one(MrBackfillEvent, "demo-beta")
            assert (mr.mr_state, mr.merged_at) == ("merged", merged.merged_at)
            (r,) = merged.repo_ranges
            assert (mr.failed_commit_sha, mr.green_commit_sha, mr.merged_commit_sha) == (
                r.failed_sha,
                r.green_sha,
                r.merged_sha,
            )
            assert mr.repo_diff_ranges == [
                {
                    **r.model_dump(),
                    "diff_base_sha": r.failed_sha,
                    "diff_head_sha": r.green_sha,
                    "diff_uri": mr.human_net_diff_uri,
                }
            ]
            assert (
                mr.human_modified_files
                == mr.candidate_modified_files
                == [{"repo_id": "beta-web", "path": "package.json"}]
            )
            assert (
                storage.get_bytes(mr.human_net_diff_uri)
                == (fixtures / "ba_and_mr_samples/beta/human.diff").read_bytes()
            )
            assert mr.click_apply_event and mr.candidate_fingerprint
            assert (
                db.get_one(HealingTask, "demo-beta").post_adoption_label,
                mr.diff_similarity_score,
            ) == ("ACCEPTED_CLICK", 1.0)
            return mr.last_synced_at

    stamp = assert_merged()
    assert collector.sync_mr_backfill() == 0
    assert assert_merged() == stamp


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
