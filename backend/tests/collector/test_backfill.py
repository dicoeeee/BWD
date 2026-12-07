from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

import pytest
from mr_history import build_mr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bwd.apps.worker import main as worker
from bwd.kernel.enums import MrLifecycleState
from bwd.kernel.errors import ConflictError
from bwd.kernel.models.collector import HealingTask, MrBackfillEvent
from bwd.ports.code_host import MrLifecycleSnapshot


def test_per_repo_git_history_is_preserved_in_db_and_objects(
    collector, host, engine, storage, tmp_path
):
    collector.sync_ba()
    repos = {name: tmp_path / name for name in ("alpha-core", "alpha-api")}
    primary, other = [build_mr(path, name == "alpha-core") for name, path in repos.items()]
    life = host.get_mr_lifecycle("alpha-core", "42")
    host.register(life.model_copy(update={"repo_ranges": (other, primary)}), repos)
    collector.sync_mr_backfill()
    with Session(engine) as db:
        event = db.get(MrBackfillEvent, "demo-alpha")
        assert event.failed_commit_sha == primary.failed_sha
        assert event.green_commit_sha == primary.green_sha
        assert event.merged_commit_sha == primary.merged_sha
        assert sorted((f["repo_id"], f["path"]) for f in event.human_modified_files) == [
            ("alpha-api", "pom.xml"),
            ("alpha-core", "pom.xml"),
        ]
        ranges = {item["repo_id"]: item for item in event.repo_diff_ranges}
        combined = storage.get_bytes(event.human_net_diff_uri).decode()
        for r in (other, primary):
            archived = ranges[r.repo_id]
            assert archived["diff_base_sha"] == r.failed_sha
            assert archived["diff_head_sha"] == (r.green_sha or r.source_head_sha) != r.merged_sha
            patch = storage.get_bytes(archived["diff_uri"]).decode()
            assert patch in combined and f"+{r.repo_id}\n" in patch
        assert "other" not in combined and "after-green" not in combined


def test_backfill_labels_and_rule_callback_survive_ba_correction(collector, host, ba, engine):
    collector.sync_ba()
    collector.record_validation_facts("demo-beta", rule_hit=True)
    collector.record_validation_facts("demo-beta", rule_hit=True)
    collector.sync_mr_backfill()
    with Session(engine) as db:
        for key, label in [
            ("demo-beta", "ACCEPTED_CLICK"),
            ("manual-beta", "SUSPECTED_MANUAL_ADOPT"),
            ("replaced-beta", "SUSPECTED_REPLACED"),
            ("demo-gamma", "N/A"),
        ]:
            assert db.get(HealingTask, key).post_adoption_label == label
        event = db.get(MrBackfillEvent, "demo-beta")
        assert event.click_apply_event and event.candidate_fingerprint
        assert event.candidate_modified_files == [{"repo_id": "beta-web", "path": "package.json"}]
        assert event.diff_similarity_score == 1
    original = ba.get_task_bundle("demo-beta")
    ba.upload_report(
        "demo-beta",
        1,
        ba.fetch_artifact_bytes(original.rounds[0].artifact_refs["report"]).replace(
            b"local_verified", b"repair_advised"
        ),
        original.task.ba_updated_at + timedelta(days=3),
    )
    collector.sync_ba()
    with Session(engine) as db:
        beta = db.get_one(HealingTask, "demo-beta")
        assert beta.signal_tags == ["FAKE_FIX_RULE_TRIGGERED"]
        assert beta.post_adoption_label == "N/A"
        assert db.get_one(MrBackfillEvent, "demo-beta").diff_similarity_score is None


def test_open_mr_no_followup_is_reclassified_on_late_merge(collector, host, engine):
    merged = host.get_mr_lifecycle("beta-web", "43")
    host.register(
        MrLifecycleSnapshot(repo_id="beta-web", mr_iid="43", mr_state="open", repo_ranges=()), {}
    )
    collector.sync_ba()
    collector.sync_mr_backfill()
    with Session(engine) as db:
        assert db.get(HealingTask, "manual-beta").post_adoption_label == "NO_FOLLOWUP"
    host.register(merged, {})
    collector.sync_mr_backfill()
    with Session(engine) as db:
        assert db.get(HealingTask, "manual-beta").post_adoption_label == "SUSPECTED_MANUAL_ADOPT"


def test_conflicting_merge_facts_leave_the_last_observation_intact(collector, host, engine):
    merged = host.get_mr_lifecycle("beta-web", "42")
    collector.sync_ba()
    collector.sync_mr_backfill()
    with Session(engine) as db:
        stamp = db.get_one(MrBackfillEvent, "demo-beta").last_synced_at

    host.register(merged.model_copy(update={"mr_state": MrLifecycleState.OPEN}), {})
    with pytest.raises(ConflictError, match="merge metadata"):
        collector.sync_mr_backfill()
    with Session(engine) as db:
        mr = db.get_one(MrBackfillEvent, "demo-beta")
        assert (mr.mr_state, mr.merged_at, mr.last_synced_at) == ("merged", merged.merged_at, stamp)
        assert db.get_one(HealingTask, "demo-beta").post_adoption_label == "ACCEPTED_CLICK"
        assert mr.diff_similarity_score == 1.0


def test_beat_duplicate_overlap_and_replay(collector, host, monkeypatch, engine, storage):
    job = "collector.sync_mr_backfill"
    assert worker.app.conf.beat_schedule[job]["task"] == job
    task = worker.app.tasks[job]
    monkeypatch.setattr(worker, "get_collector", lambda: collector)
    collector.sync_ba()
    original = host.get_mr_lifecycle
    entered, release = Event(), Event()

    def pause(*args):
        entered.set()
        assert release.wait(10)
        return original(*args)

    monkeypatch.setattr(host, "get_mr_lifecycle", pause)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(task.apply, throw=True)
        try:
            assert entered.wait(10)
            assert task.apply(throw=True).result == 0
        finally:
            release.set()
        assert first.result().result == 5
    original_objects = dict(storage.objects)
    assert task.apply(throw=True).result == 0
    assert storage.objects == original_objects
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(MrBackfillEvent)) == 5


def test_failed_range_does_not_replace_previous_archives(
    collector, host, storage, engine, monkeypatch
):
    collector.sync_ba()
    collector.sync_mr_backfill()
    with Session(engine) as db:
        original = db.get(MrBackfillEvent, "demo-alpha").repo_diff_ranges
    snapshot = host.get_mr_lifecycle("alpha-core", "42")
    other = snapshot.repo_ranges[0].model_copy(update={"repo_id": "other"})
    monkeypatch.setattr(
        host,
        "get_mr_lifecycle",
        lambda *args: snapshot.model_copy(update={"repo_ranges": (*snapshot.repo_ranges, other)}),
    )

    def fail(*args):
        raise ConnectionError("temporary Git error")

    monkeypatch.setattr(host, "compute_commit_diff", fail)
    with pytest.raises(ConnectionError):
        collector.sync_mr_backfill()
    with Session(engine) as db:
        assert db.get(MrBackfillEvent, "demo-alpha").repo_diff_ranges == original
    assert storage.get_bytes(original[0]["diff_uri"])


def test_policy_banned_empty_lookup_and_independent_validation_facts(collector, ba, engine):
    from bwd.ports.ba import BaTaskBundle

    original = ba.get_task_bundle("demo-gamma")
    report = ba.fetch_artifact_bytes(original.rounds[0].artifact_refs["report"])
    raw = original.model_dump()
    raw["rounds"][0]["case_access_records"] = []
    raw["task"]["ba_updated_at"] += timedelta(days=2)
    ba.publish(BaTaskBundle.model_validate(raw))
    ba.upload_report(
        "demo-gamma",
        1,
        report.replace(b"repair_advised", b"unresolved"),
        raw["task"]["ba_updated_at"] + timedelta(days=1),
    )
    collector.sync_ba()
    collector.record_validation_facts("demo-beta", manifest_error=True)
    collector.record_validation_facts("demo-gamma", rule_hit=True)
    with Session(engine) as db:
        assert db.get(HealingTask, "demo-gamma").signal_tags == [
            "FAKE_FIX_RULE_TRIGGERED",
            "POLICY_EXPECTED_HANDOFF",
        ]
        assert set(db.get(HealingTask, "demo-beta").signal_tags) == {
            "MANIFEST_ERROR",
            "SINGLE_ROUND_CLEAN_PASS",
        }


def test_missing_source_head_never_uses_merge_commit_or_claims_adoption(collector, host, engine):
    collector.sync_ba()
    collector.sync_mr_backfill()
    life = host.get_mr_lifecycle("beta-web", "42")
    r = life.repo_ranges[0].model_copy(update={"green_sha": None, "source_head_sha": None})
    host.register(life.model_copy(update={"repo_ranges": (r,)}), {})
    collector.sync_mr_backfill()
    with Session(engine) as db:
        event = db.get(MrBackfillEvent, "demo-beta")
        assert event.merged_commit_sha == r.merged_sha
        assert event.green_commit_sha is None and event.diff_similarity_score is None
        assert event.repo_diff_ranges[0]["diff_head_sha"] is None
        assert event.human_net_diff_uri is None and event.human_modified_files == []
        assert db.get(HealingTask, "demo-beta").post_adoption_label == "N/A"


def test_late_click_is_archived_by_ba_and_backfill_reuses_it(collector, ba, engine, monkeypatch):
    collector.sync_ba()
    collector.sync_mr_backfill()
    original = ba.get_task_bundle("manual-beta")
    stamp = original.task.ba_updated_at + timedelta(days=5)
    task = original.task.model_copy(update={"ba_updated_at": stamp})
    ba.publish(
        original.model_copy(
            update={"task": task, "click_apply_event": True, "click_apply_at": stamp}
        )
    )
    assert collector.sync_ba() == 1
    with Session(engine) as db:
        event = db.get_one(MrBackfillEvent, "manual-beta")
        assert event.click_apply_event and event.click_apply_at == stamp
        assert db.get_one(HealingTask, "manual-beta").post_adoption_label == "ACCEPTED_CLICK"
        assert event.diff_similarity_score == 1.0
        synced_at = event.last_synced_at

    def offline(key):
        raise ConnectionError("BA offline after capture")

    monkeypatch.setattr(ba, "get_task_bundle", offline)
    assert collector.sync_mr_backfill() == 0
    with Session(engine) as db:
        assert db.get_one(MrBackfillEvent, "manual-beta").last_synced_at == synced_at


def test_upgrade_tags_archived_tasks_behind_ba_cursor_without_fetching_old_bundles(
    collector, ba, engine, monkeypatch
):
    from bwd.kernel.models.collector import SyncCursor

    collector.sync_ba()
    with Session(engine) as db, db.begin():
        cursor = db.get(SyncCursor, "collector.sync_ba").cursor
        alpha = db.get(HealingTask, "demo-alpha")
        alpha.signal_tags = []
        local = db.get(HealingTask, "demo-beta")
        local.repo_id = local.mr_iid = local.mr_ref = None
        local.entry_scenario = "local_compile"
        local.signal_tags = []

    def unavailable(key):
        raise AssertionError("historical BA bundle no longer retained")

    monkeypatch.setattr(ba, "get_task_bundle", unavailable)
    assert collector.sync_ba() == collector.sync_ba() == 0
    with Session(engine) as db:
        assert db.get(SyncCursor, "collector.sync_ba").cursor == cursor
        assert set(db.get(HealingTask, "demo-alpha").signal_tags) == {
            "LOCAL_PASS_OUTER_FAIL@round1",
            "MANIFEST_ERROR",
            "TIMEOUT_SUCCESS",
            "MULTI_ROUND_SUCCESS",
        }
        assert db.get(HealingTask, "demo-beta").signal_tags == ["SINGLE_ROUND_CLEAN_PASS"]
