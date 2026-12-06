from datetime import timedelta

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from bwd.domains.collector.facade import Collector
from bwd.kernel.digests import compute_lineage_id
from bwd.kernel.models.collector import (
    HealingRound,
    HealingTask,
    MrBackfillEvent,
    RoundAttempt,
    RoundClassification,
    SyncCursor,
)
from bwd.ports.ba import BaTaskBundle

JOB = "collector.sync_ba"


@pytest.mark.parametrize("interrupt", [False, True], ids=["continuous", "restart"])
def test_two_pages_restart_and_late_report(collector, ba, storage, engine, monkeypatch, interrupt):
    collector.sync_ba()
    template = ba.get_task_bundle("demo-alpha")
    stamp = template.task.ba_updated_at + timedelta(days=3)
    for index in reversed(range(201)):
        key = f"batch-{index:03}"
        task = template.task.model_copy(update={"healing_task_id": key, "ba_updated_at": stamp})
        timeout = template.rounds[1].model_copy(update={"round_no": 1, "invocation_id": key})
        ba.publish(BaTaskBundle(task=task, rounds=(timeout,)))

    calls = []
    original = ba.list_updated_tasks

    def list_page(cursor, limit):
        page = original(cursor, limit)
        calls.append((cursor, limit, len(page.items), page.next_cursor))
        if interrupt and len(calls) == 2:
            raise ConnectionError("lost connection on second page")
        return page

    monkeypatch.setattr(ba, "list_updated_tasks", list_page)
    if interrupt:
        with pytest.raises(ConnectionError):
            collector.sync_ba()
        with Session(engine) as db:
            checkpoint = db.get(SyncCursor, JOB).cursor
            assert calls[0][1:] == (200, 200, checkpoint)
            assert db.get(HealingTask, "batch-200") is None
        collector = Collector(engine, ba, storage)
        assert collector.sync_ba() == 1
        assert calls[1] == calls[2] and calls[2][:3] == (checkpoint, 200, 1)
    else:
        assert collector.sync_ba() == 201
        assert [c[1:3] for c in calls] == [(200, 200), (200, 1)]
        assert calls[1][0] == calls[0][3]
    with Session(engine) as db:
        assert db.get(HealingRound, ("batch-000", 1)).report_missing
        keys = db.scalars(
            select(HealingTask.healing_task_id).where(HealingTask.ba_updated_at == stamp)
        )
        assert set(keys) == {f"batch-{n:03}" for n in range(201)}
    data = ba.fetch_artifact_bytes(template.rounds[0].artifact_refs["report"])
    data = data.replace(b"demo-alpha-1", b"batch-000")
    late = stamp + timedelta(days=2)
    ba.upload_report("batch-000", 1, data, late)
    assert collector.sync_ba() == 1
    assert collector.sync_ba() == 0
    with Session(engine) as db:
        assert db.get(HealingTask, "batch-000").ba_updated_at == late
        row = db.get(HealingRound, ("batch-000", 1))
        assert row.scheduler_exit_reason == "timeout_30m"
        assert not row.report_missing and row.agent_report_outcome == "local_verified"
        assert storage.get_bytes(row.artifacts_uris["report"]) == data
        assert db.get(RoundAttempt, ("batch-000", 1)).evidence_ref == row.artifacts_uris["report"]
        assert (
            db.scalars(select(RoundClassification).filter_by(healing_task_id="batch-000"))
            .one()
            .primary_category
            == "build/toolchain"
        )


def test_rollback_preserves_previous_page_and_artifact_bytes(
    collector, ba, storage, engine, monkeypatch
):
    collector.sync_ba()
    with Session(engine) as db:
        before = db.get(SyncCursor, JOB).cursor
        uri = db.get(HealingRound, ("demo-alpha", 1)).artifacts_uris["report"]
    previous = storage.get_bytes(uri)
    stamp = ba.get_task_bundle("demo-gamma").task.ba_updated_at + timedelta(days=1)
    ba.upload_report("demo-alpha", 1, previous.replace(b"local_verified", b"unresolved"), stamp)
    ba.upload_report("demo-beta", 1, b"second update", stamp)
    fetch = ba.fetch_artifact_bytes

    def fail(ref):
        if "demo-beta" in ref:
            raise ConnectionError("artifact unavailable")
        return fetch(ref)

    with monkeypatch.context() as patch:
        patch.setattr(ba, "fetch_artifact_bytes", fail)
        with pytest.raises(ConnectionError):
            collector.sync_ba()
    with Session(engine) as db:
        assert db.get(SyncCursor, JOB).cursor == before
        first = db.get(HealingRound, ("demo-alpha", 1))
        assert first.agent_report_outcome == "local_verified"
        assert storage.get_bytes(first.artifacts_uris["report"]) == previous
    assert collector.sync_ba() == 2
    with Session(engine) as db:
        assert db.get(HealingRound, ("demo-alpha", 1)).agent_report_outcome == "unresolved"


def test_checkpoint_failure_replays_committed_facts_without_churn(collector, engine, storage):
    def fail_checkpoint(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith(("INSERT INTO sync_cursors", "UPDATE sync_cursors")):
            # A separate connection must see the whole page before the cursor write.
            with Session(engine) as other:
                assert other.scalar(select(func.count()).select_from(HealingTask)) == 5
                assert other.scalar(select(func.count()).select_from(RoundClassification)) == 5
            raise ConnectionError("checkpoint failed")

    event.listen(engine, "before_cursor_execute", fail_checkpoint)
    try:
        with pytest.raises(ConnectionError):
            collector.sync_ba()
    finally:
        event.remove(engine, "before_cursor_execute", fail_checkpoint)

    def facts():
        with Session(engine) as db:
            return (
                sorted(db.scalars(select(RoundClassification.id))),
                sorted(db.scalars(select(HealingRound.updated_at))),
                len(storage.objects),
            )

    with Session(engine) as db:
        assert db.get(SyncCursor, JOB) is None
    committed = facts()
    collector.sync_ba()
    assert facts() == committed


def test_delayed_multi_object_report_and_correction_are_round_local(collector, ba, engine):
    raw = ba.get_task_bundle("demo-alpha").model_dump()
    stamp = raw["task"]["ba_updated_at"] + timedelta(days=3)
    raw["task"]["ba_updated_at"] = stamp
    raw["rounds"][1].update(report_missing=False, agent_report_outcome="local_verified")
    raw["rounds"][1]["artifact_refs"]["report"] = "ba://pending"
    ba.publish(BaTaskBundle.model_validate(raw))
    collector.sync_ba()
    with Session(engine) as db:
        timeout = db.get(HealingRound, ("demo-alpha", 2))
        assert timeout.report_missing and timeout.agent_report_outcome is None
        assert db.get(RoundAttempt, ("demo-alpha-2", 1)) is None
    body = """| 处理结果 | repair_advised |
| 绑定 Profile | demo-build v1 |
## 2. 失败与根因
### 失败对象：依赖
| 最终分类 | build/dependency-resolution | 锁文件 |
### 失败对象：编译
| 最终分类 | build/toolchain | 版本 |
## 3. 目标行为与修复依据
本轮执行 standard_flow。
"""
    ba.upload_report("demo-alpha", 2, body.encode(), stamp + timedelta(days=2))
    assert collector.sync_ba() == 1

    def classifications():
        with Session(engine) as db:
            objects = db.scalars(
                select(RoundClassification)
                .filter_by(healing_task_id="demo-alpha")
                .order_by(RoundClassification.round_no, RoundClassification.failure_object_idx)
            )
            return [(c.round_no, c.failure_object_idx, c.primary_category, c.id) for c in objects]

    first, second, third = classifications()
    assert first[:3] == (1, 1, "build/toolchain")
    assert second[:3] == (2, 1, "build/dependency-resolution")
    assert third[:3] == (2, 2, "build/toolchain")
    corrected = body.replace("### 失败对象：编译\n| 最终分类 | build/toolchain | 版本 |\n", "")
    ba.upload_report("demo-alpha", 2, corrected.encode(), stamp + timedelta(days=3))
    assert collector.sync_ba() == 1
    assert classifications() == [first, second]
    with Session(engine) as db:
        row = db.get(HealingRound, ("demo-alpha", 2))
        assert not row.report_missing and row.agent_report_outcome == "repair_advised"


@pytest.mark.parametrize(
    ("source", "snapshot", "constraint"),
    [
        ("bwd_kb", "Wiki", "chk_bwd_snapshot_not_wiki"),
        ("unqueried", "kb-1", "chk_unqueried_or_wiki_has_no_bwd_snapshot"),
        ("corp_wiki", "kb-1", "chk_unqueried_or_wiki_has_no_bwd_snapshot"),
    ],
)
def test_invalid_snapshot_rolls_back_whole_page(
    collector, engine, ba, source, snapshot, constraint
):
    raw = ba.get_task_bundle("demo-gamma").model_dump()
    raw["task"].update(case_source_type=source, bwd_snapshot_id=snapshot)
    raw["task"]["ba_updated_at"] += timedelta(days=1)
    ba.publish(BaTaskBundle.model_validate(raw))
    with pytest.raises(IntegrityError) as error:
        collector.sync_ba()
    assert error.value.orig.diag.constraint_name == constraint
    with Session(engine) as db:
        assert db.get(SyncCursor, JOB) is None
        assert db.scalar(select(func.count()).select_from(HealingTask)) == 0


def test_wiki_release_and_lineage_priority(collector, engine, ba, storage):
    raw = ba.get_task_bundle("demo-beta").model_dump()
    raw["task"].update(
        repo_id=None,
        mr_ref=None,
        mr_iid=None,
        entry_scenario="local_compile",
        release_id="rel-11",
        skill_runtime_context="local_checkout",
    )
    raw["task"]["ba_updated_at"] += timedelta(days=3)
    raw["task"]["repro_env_meta"]["expected_failure_fingerprint"] = "  lock\t file   mismatch "
    ba.publish(BaTaskBundle.model_validate(raw))
    raw["task"].update(healing_task_id="no-fp", repro_env_meta=None)
    raw["rounds"][0]["invocation_id"] = "no-fp-1"
    ba.publish(BaTaskBundle.model_validate(raw))
    collector.sync_ba()
    with Session(engine) as db:
        wiki = db.get(HealingTask, "demo-alpha")
        assert wiki.lineage_id == compute_lineage_id("alpha", "demo-alpha", "alpha-core", "42")
        assert (
            wiki.case_source_type == "corp_wiki" and wiki.release_id is wiki.bwd_snapshot_id is None
        )
        assert wiki.diff_extract_status == "failed_missing" and wiki.candidate_diff_uri is None
        beta = db.get(HealingTask, "demo-beta")
        assert beta.lineage_id == compute_lineage_id(
            "beta", "demo-beta", error_fingerprint="lock file mismatch"
        )
        assert beta.release_id == "rel-11" and beta.bwd_snapshot_id is None
        assert storage.get_bytes(beta.candidate_diff_uri) == ba.fetch_artifact_bytes(
            raw["task"]["candidate_diff_uri"]
        )
        assert db.get(HealingTask, "no-fp").lineage_id == "lin_unk_no-fp"
        assert db.get(HealingTask, "no-fp").repro_env_meta is None
        assert db.scalar(select(func.count()).select_from(MrBackfillEvent)) == 0


def test_host_attempts_override_fallback_and_partial_bundle_keeps_history(
    collector, engine, ba, monkeypatch
):
    collector.sync_ba()
    raw = ba.get_task_bundle("demo-alpha").model_dump()
    raw["task"]["ba_updated_at"] += timedelta(days=4)
    raw["rounds"] = [raw["rounds"][1]]
    row = raw["rounds"][0]
    row["artifact_refs"]["attempts"] = "ba://attempts"
    row["prev_round_memory_summary"] = "outer verification failed"
    row["token_usage"] = {"input_tokens": 9, "output_tokens": 4, "cache_read_tokens": 1}
    ba.publish(BaTaskBundle.model_validate(raw))
    data = (
        b'[{"attempt_idx":1,"decision_control":"retry"},'
        b'{"attempt_idx":2,"local_verify_result":"failed"}]'
    )
    fetch = ba.fetch_artifact_bytes
    monkeypatch.setattr(
        ba, "fetch_artifact_bytes", lambda r: data if r == "ba://attempts" else fetch(r)
    )
    ba.upload_report(
        "demo-alpha",
        2,
        b"## 4. edits\nnew\n## 5. checks\nfailed",
        raw["task"]["ba_updated_at"] + timedelta(days=1),
    )
    collector.sync_ba()
    with Session(engine) as db:
        first = db.get(HealingRound, ("demo-alpha", 1))
        assert (
            first.outer_verify_status == "failed" and first.agent_report_outcome == "local_verified"
        )
        attempt = db.get(RoundAttempt, ("demo-alpha-1", 1))
        assert "pom.xml" in attempt.decision_control and "mvn verify" in attempt.local_verify_result
        second = db.get(HealingRound, ("demo-alpha", 2))
        assert second.prev_round_memory_summary == "outer verification failed"
        assert second.token_usage["output_tokens"] == 4
        assert db.get(RoundAttempt, ("demo-alpha-2", 1)).decision_control == "retry"
        assert db.get(RoundAttempt, ("demo-alpha-2", 2)).local_verify_result == "failed"


def test_mismatched_invocation_report_keeps_raw_bytes_without_writing_derived_facts(
    collector, engine, ba, storage
):
    collector.sync_ba()
    alpha = ba.get_task_bundle("demo-alpha")
    round1_report = ba.fetch_artifact_bytes(alpha.rounds[0].artifact_refs["report"])
    ba.upload_report(
        "demo-alpha", 2, round1_report, alpha.task.ba_updated_at + timedelta(days=5)
    )
    assert collector.sync_ba() == 1
    with Session(engine) as db:
        second = db.get(HealingRound, ("demo-alpha", 2))
        assert second.report_missing is True
        assert second.agent_report_outcome is None
        assert storage.get_bytes(second.artifacts_uris["mismatched_report"]) == round1_report
        assert db.get(RoundAttempt, ("demo-alpha-2", 1)) is None
        assert not db.scalars(
            select(RoundClassification).filter_by(healing_task_id="demo-alpha", round_no=2)
        ).all()
