from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bwd.kernel.models.collector import HealingRound, HealingTask, MrBackfillEvent
from bwd.ports.code_host import MrLifecycleSnapshot

TAGS = {"LOCAL_PASS_OUTER_FAIL@round1", "TIMEOUT_SUCCESS", "MULTI_ROUND_SUCCESS", "MANIFEST_ERROR"}


def test_wiki_timeout_archive_and_late_merge_update_original_task(collector, engine, host, storage):
    collector.sync_ba()
    key = "demo-alpha"
    merged = host.get_mr_lifecycle("alpha-core", "42")
    with Session(engine) as db:
        task = db.get(HealingTask, key)
        finished, started, lineage = task.task_finished_at, task.task_started_at, task.lineage_id
        assert (
            task.case_source_type == "corp_wiki" and task.release_id is task.bwd_snapshot_id is None
        )
        assert set(task.signal_tags) == TAGS
        assert task.diff_extract_status == "failed_missing" and task.candidate_diff_uri is None
        first, last = [db.get(HealingRound, (key, n)) for n in (1, 2)]
        assert (first.agent_report_outcome, first.outer_verify_status) == (
            "local_verified",
            "failed",
        )
        assert storage.get_bytes(first.artifacts_uris["report"])
        assert (last.scheduler_exit_reason, last.outer_verify_status) == ("timeout_30m", "success")
        assert last.report_missing and last.agent_report_outcome is None
        assert "manifest" not in last.artifacts_uris and storage.get_bytes(
            last.artifacts_uris["scheduler_log"]
        )

    host.register(
        MrLifecycleSnapshot(repo_id="alpha-core", mr_iid="42", mr_state="open", repo_ranges=()), {}
    )
    assert collector.sync_mr_backfill(as_of=finished + timedelta(days=2)) == 0
    collector.sync_mr_backfill(as_of=finished + timedelta(days=7))
    with Session(engine) as db:
        assert db.get(MrBackfillEvent, key).mr_state == "open"
        previous_count = db.scalar(select(func.count()).select_from(HealingTask))
    assert merged.merged_at > finished + timedelta(days=7)
    host.register(merged, {})
    assert collector.sync_mr_backfill(as_of=merged.merged_at) >= 1
    assert collector.sync_mr_backfill(as_of=merged.merged_at) == 0
    with Session(engine) as db:
        task = db.get(HealingTask, key)
        assert (task.task_started_at, task.lineage_id) == (started, lineage)
        assert set(task.signal_tags) == TAGS and task.post_adoption_label == "N/A"
        event = db.scalars(select(MrBackfillEvent).filter_by(healing_task_id=key)).one()
        assert event.mr_state == "merged" and event.merged_at == merged.merged_at
        assert event.human_modified_files == [{"repo_id": "alpha-core", "path": "pom.xml"}]
        assert event.candidate_modified_files == [{"repo_id": "alpha-core", "path": "pom.xml"}]
        assert event.candidate_fingerprint == db.get(HealingRound, (key, 1)).candidate_fingerprint
        assert b"testRelease" in storage.get_bytes(event.human_net_diff_uri)
        assert db.scalar(select(func.count()).select_from(HealingTask)) == previous_count
