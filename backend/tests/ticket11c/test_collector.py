from datetime import UTC, datetime, timedelta, timezone

import pytest
from gate_fixtures import GateBatch
from skill_fixtures import DEFAULT, MR, definition
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from workbench_fixtures import task

from bwd.domains.collector.facade import SYNC_BA_JOB
from bwd.domains.evaluation._internal import findings
from bwd.domains.evaluation.facade import Evaluation
from bwd.kernel.errors import ConflictError
from bwd.kernel.models import HealingRound, HealingTask, Skill, SkillBinding, SyncCursor

TICK = timedelta(microseconds=1)
BAD = b"diff --git a/Jenkinsfile b/Jenkinsfile\n"


def route(db, at, status="active", repo="alpha-core"):
    db.add(Skill(**definition("new-route")))
    db.flush()
    db.add(
        SkillBinding(
            skill_id="new-route",
            binding_id="changed",
            entry_scenario=MR,
            scope_level="repo",
            product_id="alpha",
            project_id="core",
            repo_id=repo,
            status=status,
            updated_at=at,
        )
    )


@pytest.mark.parametrize("status,finished", [("active", True), ("inactive", False)])
def test_late_page_rollback_explicit_repair_and_pinning(engine, collector, ba, status, finished):
    b = ba.get_task_bundle("demo-alpha")
    # Force this task to the end of the BA page, after other rows have been flushed.
    stamp = b.task.ba_updated_at + timedelta(days=5)
    late = b.task.model_copy(
        update={
            "ba_updated_at": stamp,
            "task_finished_at": b.task.task_finished_at if finished else None,
        }
    )
    ba.publish(b.model_copy(update={"task": late}))
    with Session(engine) as db, db.begin():
        route(db, stamp if finished else late.task_started_at + TICK, status)
    with pytest.raises(ConflictError, match="skill_id"):
        collector.sync_ba()
    with Session(engine) as db:
        assert db.get(SyncCursor, SYNC_BA_JOB) is None
        assert db.scalar(select(HealingTask)) is None
        assert db.scalar(select(HealingRound)) is None
    for offset, explicit in [(1, DEFAULT), (2, None)]:
        updated = late.model_copy(update={"ba_updated_at": stamp + offset * TICK})
        ba.publish(b.model_copy(update={"skill_id": explicit, "task": updated}))
        assert collector.sync_ba() == (5 if explicit else 1)
        with Session(engine) as db:
            row = db.get_one(HealingTask, late.healing_task_id)
            assert (row.skill_id, row.skill_resolution_source) == (DEFAULT, "ba_explicit")


@pytest.mark.parametrize("when", ["at_finish", "after_upload", "other_repo"])
def test_safe_binding_windows(engine, collector, ba, when):
    b = ba.get_task_bundle("demo-alpha").task
    with Session(engine) as db, db.begin():
        if when == "other_repo":
            route(db, b.ba_updated_at, repo="elsewhere")
        else:
            route(db, b.task_finished_at if when == "at_finish" else b.ba_updated_at + TICK)
    assert collector.sync_ba() == 5
    with Session(engine) as db:
        row = db.get_one(HealingTask, b.healing_task_id)
        assert row.skill_id == (DEFAULT if when == "other_repo" else "new-route")
        assert row.skill_resolution_source == "binding_resolved"


@pytest.fixture
def domain(engine, storage, tmp_path, monkeypatch):
    return GateBatch(engine, storage, tmp_path, monkeypatch).domain


def archived(db, key, uri):
    row = task(db, key)
    row.candidate_diff_uri = uri
    row.diff_extract_status = "extracted"


def scan(domain, storage):
    storage.reads.clear()
    domain.scan_archived()
    return sorted(storage.reads)


def test_incremental_by_rule_and_task_or_round_update(domain, storage, engine, monkeypatch):
    old = storage.put_bytes("old", BAD)
    new = storage.put_bytes("new", b"new")
    changed = storage.put_bytes("changed", b"changed")
    with Session(engine) as db, db.begin():
        archived(db, "z", old)
    assert scan(domain, storage) == [old]
    restarted = Evaluation(engine, domain.service, storage=storage)
    assert scan(restarted, storage) == []  # Includes the scanner's own S2 update.
    with Session(engine) as db:
        assert db.get_one(SyncCursor, f"evaluation.scan_archived:{findings.RULE_VERSION}").cursor
    with Session(engine) as db, db.begin():
        archived(db, "a", new)
    assert scan(domain, storage) == [new]
    with Session(engine) as db, db.begin():
        row = db.get_one(HealingTask, "z")
        row.candidate_diff_uri = changed
        row.updated_at = datetime.now(UTC)
    assert scan(domain, storage) == [changed]
    with Session(engine) as db, db.begin():
        round_ = db.get_one(HealingRound, ("a", 1))
        round_.artifacts_uris = {"candidate_diff": old}
        round_.updated_at = datetime.now(UTC)
    assert old in scan(domain, storage)
    assert scan(domain, storage) == []
    monkeypatch.setattr(findings, "RULE_VERSION", "next")
    assert scan(domain, storage) == sorted([old, changed, new])
    assert scan(domain, storage) == []
    assert {(f.source_ref_id, f.rule_version) for f in domain.list_findings()} >= {
        ("a", "next"),
        ("z", "v1"),
    }


def test_failure_does_not_checkpoint_past_gap_or_starve_later_rows(domain, engine, storage):
    good = storage.put_bytes("good", BAD)
    missing = "s3://test/retry"
    with Session(engine) as db, db.begin():
        archived(db, "first", missing)
        archived(db, "last", good)
    assert scan(domain, storage) == sorted([missing, good])
    assert [f.source_ref_id for f in domain.list_findings()] == ["last"]
    storage.put_bytes("retry", BAD)
    assert missing in scan(domain, storage)
    assert {f.source_ref_id for f in domain.list_findings()} == {"first", "last"}
    assert scan(domain, storage) == []


def test_watermark_waits_for_older_uncommitted_writer(domain, engine, storage):
    slow = storage.put_bytes("slow", b"slow")
    fast = storage.put_bytes("fast", b"fast")
    with Session(engine) as writer, writer.begin():
        archived(writer, "a", slow)
        writer.flush()
        with Session(engine) as second, second.begin():
            archived(second, "b", fast)
        assert scan(domain, storage) == [fast]
        assert scan(domain, storage) == []
    assert scan(domain, storage) == [slow]
    assert scan(domain, storage) == []


def test_gap_retries_only_failed_task_and_later_changes(domain, engine, storage):
    old = storage.put_bytes("later", BAD)
    new = storage.put_bytes("revised", b"new")
    missing = "s3://test/unavailable"
    with Session(engine) as db, db.begin():
        archived(db, "a", missing)
        archived(db, "b", old)
    assert scan(domain, storage) == sorted([old, missing])
    assert scan(domain, storage) == [missing]
    with Session(engine) as db, db.begin():
        # A direct historical correction with no application timestamp bump.
        db.get_one(HealingTask, "b").candidate_diff_uri = new
    assert scan(domain, storage) == sorted([missing, new])
    storage.put_bytes("unavailable", BAD)
    assert scan(domain, storage) == [missing]
    assert scan(domain, storage) == []


@pytest.mark.parametrize("finished", [True, False], ids=["finish", "start"])
@pytest.mark.parametrize("conflict", [False, True], ids=["at_reference", "inside_window"])
def test_rework1_naive_execution_time_is_utc_for_binding_and_storage(
    engine, collector, ba, finished, conflict
):
    # A naive timestamp sent directly to PostgreSQL would be interpreted as UTC+9.
    def non_utc_session(conn):
        conn.exec_driver_sql("SET LOCAL TIME ZONE 'Asia/Tokyo'")

    event.listen(engine, "begin", non_utc_session)
    original = ba.get_task_bundle("demo-alpha")
    start = original.task.task_started_at
    end = original.task.task_finished_at if finished else None
    ref = end or start
    updated = (original.task.ba_updated_at + timedelta(days=5)).astimezone(
        timezone(timedelta(hours=-5))
    )
    incoming = original.task.model_copy(
        update={
            "task_started_at": start.replace(tzinfo=None),
            "task_finished_at": end.replace(tzinfo=None) if end else None,
            "ba_updated_at": updated,
        }
    )
    ba.publish(original.model_copy(update={"task": incoming}))
    with Session(engine) as db, db.begin():
        route(db, ref + TICK if conflict else ref)

    if conflict:
        with pytest.raises(ConflictError, match="skill_id"):
            collector.sync_ba()
        with Session(engine) as db:
            assert db.get(SyncCursor, SYNC_BA_JOB) is None
            assert db.scalar(select(HealingTask)) is None
            assert db.scalar(select(HealingRound)) is None
        corrected = incoming.model_copy(update={"ba_updated_at": updated + TICK})
        ba.publish(original.model_copy(update={"task": corrected, "skill_id": DEFAULT}))

    assert collector.sync_ba() == 5
    with Session(engine) as db:
        row = db.get_one(HealingTask, incoming.healing_task_id)
        assert row.skill_resolution_source == ("ba_explicit" if conflict else "binding_resolved")
        assert row.skill_id == (DEFAULT if conflict else "new-route")
        assert row.task_started_at == start
        assert row.task_finished_at == end
        assert db.get_one(SyncCursor, SYNC_BA_JOB).cursor


def test_rework1_aware_start_and_naive_finish_preserve_instants(ba, engine, collector):
    original = ba.get_task_bundle("demo-alpha")
    start = original.task.task_started_at
    end = original.task.task_finished_at
    local = timezone(timedelta(hours=8))
    incoming = original.task.model_copy(
        update={
            "task_started_at": start.astimezone(local),
            "task_finished_at": end.replace(tzinfo=None),
            "ba_updated_at": original.task.ba_updated_at + TICK,
        }
    )
    ba.publish(original.model_copy(update={"task": incoming}))
    assert collector.sync_ba() == 5
    with Session(engine) as db:
        row = db.get_one(HealingTask, incoming.healing_task_id)
        assert (row.task_started_at, row.task_finished_at) == (start, end)


def test_rework1_same_transaction_retry_reads_only_failed_tail(
    domain, engine, storage, monkeypatch
):
    uris = [storage.put_bytes(f"batch/{i:03}", BAD if i == 0 else b"clean") for i in range(200)]
    with Session(engine) as db, db.begin():
        for i, uri in enumerate(uris):
            archived(db, f"batch-{i:03}", uri)
    read = storage.get_bytes
    failures = 2

    def flaky(uri):
        nonlocal failures
        data = read(uri)
        if uri == uris[-1] and failures:
            failures -= 1
            raise TimeoutError("retry the final task")
        return data

    monkeypatch.setattr(storage, "get_bytes", flaky)
    runs = [scan(Evaluation(engine, domain.service, storage=storage), storage) for _ in range(4)]
    counts = [len(run) for run in runs]
    print("same transaction, S3 get_bytes per scan", counts)
    assert counts == [200, 1, 1, 0]
    assert runs == [uris, [uris[-1]], [uris[-1]], []]
    assert [f.source_ref_id for f in domain.list_findings()] == ["batch-000"]


def test_rework1_same_group_retry_still_detects_independent_rewrite(domain, engine, storage):
    old = storage.put_bytes("old", b"before")
    other = storage.put_bytes("other", BAD)
    missing = "s3://test/tail"
    with Session(engine) as db, db.begin():
        archived(db, "a", old)
        archived(db, "b", other)
        archived(db, "c", missing)
    assert scan(domain, storage) == sorted([old, other, missing])
    assert scan(domain, storage) == [missing]
    edited = storage.put_bytes("edited", BAD)
    with Session(engine) as db, db.begin():
        db.get_one(HealingTask, "a").candidate_diff_uri = edited
    assert scan(domain, storage) == sorted([edited, missing])
    storage.put_bytes("tail", b"fixed")
    assert scan(domain, storage) == [missing]
    assert scan(domain, storage) == []
    assert {f.source_ref_id for f in domain.list_findings()} == {"a", "b"}
