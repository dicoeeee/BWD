from datetime import timedelta

import pytest

from bwd.kernel.errors import NotFoundError


def tail(ba):
    page = ba.list_updated_tasks()
    while page.has_more:
        page = ba.list_updated_tasks(page.next_cursor)
    return page


def test_keyset_ties_and_late_upload(ports, ba_feed):
    ba = ports.ba
    last = tail(ba)
    checkpoint = last.next_cursor
    template = ba.get_task_bundle("demo-alpha")
    stamp = last.items[-1].ba_updated_at + timedelta(days=3)
    for index in reversed(range(201)):
        key = f"batch-{index:03}"
        task = template.task.model_copy(update={"healing_task_id": key, "ba_updated_at": stamp})
        rounds = tuple(
            r.model_copy(update={"invocation_id": f"{key}-{r.round_no}"}) for r in template.rounds
        )
        ba_feed.publish(template.model_copy(update={"task": task, "rounds": rounds}))
    first = ba.list_updated_tasks(checkpoint)
    assert first.has_more and len(first.items) == 200
    second = ba.list_updated_tasks(first.next_cursor)
    assert not second.has_more and len(second.items) == 1
    assert [t.healing_task_id for t in first.items + second.items] == [
        f"batch-{i:03}" for i in range(201)
    ]
    assert ba.list_updated_tasks(second.next_cursor).next_cursor == second.next_cursor
    ba_feed.upload_report("batch-000", 2, b"late", stamp + timedelta(days=2))
    late = ba.list_updated_tasks(second.next_cursor)
    assert [t.healing_task_id for t in late.items] == ["batch-000"]
    updated = ba.get_task_bundle("batch-000").rounds[1]
    assert not updated.report_missing
    assert ba.fetch_artifact_bytes(updated.artifact_refs["report"]) == b"late"


def test_anti_02_wiki_timeout_missing_manifest_and_report(ports):
    ba = ports.ba
    bundle = ba.get_task_bundle("demo-alpha")
    task = bundle.task
    assert task.case_source_type == "corp_wiki" and task.bwd_snapshot_id is task.release_id is None
    assert task.outer_final_status == "success" and task.diff_extract_status == "failed_missing"
    assert task.candidate_diff_uri is None and task.repro_env_meta.repro_build_cmd == "mvn verify"
    first, last = bundle.rounds
    assert (first.agent_report_outcome, first.outer_verify_status) == ("local_verified", "failed")
    assert (last.scheduler_exit_reason, last.outer_verify_status) == ("timeout_30m", "success")
    assert last.report_missing and last.agent_report_outcome is None
    assert {"report", "manifest"}.isdisjoint(last.artifact_refs)
    assert b"MANIFEST_ERROR" in ba.fetch_artifact_bytes(last.artifact_refs["scheduler_log"])
    assert first.invocation_id.encode() in ba.fetch_artifact_bytes(first.artifact_refs["report"])
    with pytest.raises(TypeError):
        first.artifact_refs["report"] = "other"
    beta = ba.get_task_bundle("demo-beta")
    assert beta.click_apply_event and ba.fetch_artifact_bytes(beta.task.candidate_diff_uri)
    assert ba.get_task_bundle("demo-gamma").task.outer_final_status == "skip"


def test_bad_cursor_and_unknown_refs(ports):
    with pytest.raises(ValueError):
        ports.ba.list_updated_tasks("bad")
    with pytest.raises(ValueError):
        ports.ba.list_updated_tasks(limit=0)
    with pytest.raises(NotFoundError):
        ports.ba.fetch_artifact_bytes("../alpha/human.diff")
    with pytest.raises(NotFoundError):
        ports.ba.get_task_bundle("missing")


def test_late_upload_at_watermark_remains_discoverable(ports, ba_feed):
    ba = ports.ba
    checkpoint = tail(ba).next_cursor
    stamp = ba.get_task_bundle("demo-alpha").task.ba_updated_at + timedelta(days=2)
    ba_feed.upload_report("demo-alpha", 2, b"late", stamp)
    assert [t.healing_task_id for t in ba.list_updated_tasks(checkpoint).items] == ["demo-alpha"]
