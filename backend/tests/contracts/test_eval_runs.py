"""Run history remains replayable across concurrent retries and cancellation."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from eval_fixtures import active, batch

from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.ports.eval_service import EvalTriggerRequest


def test_concurrent_retry_cancel_and_later_retry_preserve_all_candidate_evidence(
    eval_api, set_fault
):
    key = uuid4().hex
    active(eval_api, key)
    request = batch(key)
    set_fault(eval_api, "infra_failed")
    original = eval_api.trigger_run(request)
    set_fault(eval_api, "manifest_omission")
    retry = batch(key, attempt_seq=2, retry_of_uuid=original.run_uuid, idempotency_key=f"r2-{key}")
    with ThreadPoolExecutor(3) as pool:
        responses = list(pool.map(eval_api.trigger_run, [retry] * 3))
    (run_uuid,) = {response.run_uuid for response in responses}
    history = eval_api.list_batch_runs(request.batch_run_id)
    assert [(r.attempt_seq, r.is_effective_attempt) for r in history] == [(1, False), (2, True)]
    evidence = history[-1].fake_fix_findings
    assert evidence[0].state == "rule_triggered"
    with ThreadPoolExecutor(3) as pool:
        canceled = list(pool.map(eval_api.cancel_run, [run_uuid] * 3))
    assert all(r.execution_status == "canceled" and not r.is_effective_attempt for r in canceled)
    assert eval_api.get_run_status(original.run_uuid).is_effective_attempt
    assert eval_api.get_run_status(run_uuid).fake_fix_findings == evidence

    set_fault(eval_api, "normal")
    third = batch(key, attempt_seq=3, retry_of_uuid=original.run_uuid, idempotency_key=f"r3-{key}")
    eval_api.trigger_run(third)
    history = eval_api.list_batch_runs(request.batch_run_id)
    assert all(
        (r.batch_run_id, r.arm, r.sample_id, r.repeat_idx)
        == (request.batch_run_id, "candidate", key, 1)
        for r in history
    )
    assert [r.is_effective_attempt for r in history] == [False, False, True]
    assert [r.retry_of_uuid for r in history] == [None, original.run_uuid, original.run_uuid]
    assert history[1].fake_fix_findings == evidence
    assert history[2].actual_sample_version == history[2].sample_version == 1


def test_cancel_only_attempt_and_legacy_isolation(eval_api):
    key = uuid4().hex
    active(eval_api, key)
    request = batch(key)
    first = eval_api.trigger_run(request)
    legacy = eval_api.trigger_run(EvalTriggerRequest(eval_id=key))
    assert eval_api.get_run_status(legacy.run_uuid).batch_run_id is None
    eval_api.cancel_run(first.run_uuid)
    history = eval_api.list_batch_runs(request.batch_run_id)
    assert [(r.run_uuid, r.is_effective_attempt) for r in history] == [(first.run_uuid, False)]
    assert eval_api.list_batch_runs("other") == []
    with pytest.raises(NotFoundError):
        eval_api.cancel_run("missing")


def test_retry_preserves_frozen_snapshot_and_digest(eval_api, set_fault):
    key = uuid4().hex
    active(eval_api, key)
    set_fault(eval_api, "infra_failed")
    first = eval_api.trigger_run(batch(key))
    retry = batch(
        key,
        attempt_seq=2,
        retry_of_uuid=first.run_uuid,
        idempotency_key=f"r-{key}",
        bwd_snapshot_id="changed",
    )
    with pytest.raises(ConflictError):
        eval_api.trigger_run(retry)
    assert eval_api.get_run_status(first.run_uuid).is_effective_attempt


def test_competing_retry_keys_cannot_create_two_effective_rows(eval_api, set_fault):
    key = uuid4().hex
    active(eval_api, key)
    set_fault(eval_api, "infra_failed")
    request = batch(key)
    first = eval_api.trigger_run(request)
    set_fault(eval_api, "normal")

    def retry(suffix):
        competing = batch(
            key, attempt_seq=2, retry_of_uuid=first.run_uuid, idempotency_key=f"{key}-{suffix}"
        )
        try:
            return eval_api.trigger_run(competing).run_uuid
        except ConflictError:
            return None

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(retry, [1, 2]))
    assert results.count(None) == 1
    history = eval_api.list_batch_runs(request.batch_run_id)
    assert [(r.attempt_seq, r.is_effective_attempt) for r in history] == [(1, False), (2, True)]
    assert history[1].run_uuid in results


@pytest.mark.parametrize(
    "replay,expected_sources",
    [
        ("both_known", ("bwd-kb", "bwd-kb")),
        ("candidate_only_known", (None, "bwd-kb")),
        ("baseline_only_known", ("bwd-kb", None)),
        ("both_novel", (None, None)),
        ("source_unknown", ("corp-wiki", "corp-wiki")),
    ],
)
def test_demo_paired_replay_and_optional_finding(eval_api, monkeypatch, replay, expected_sources):
    key = uuid4().hex
    active(eval_api, key, custom_tags=[replay, "demo_rule_triggered"])
    monkeypatch.setattr(eval_api, "fast_demo_mode", True)
    for arm, source in zip(("baseline", "candidate"), expected_sources, strict=True):
        run = eval_api.trigger_run(batch(key, arm=arm, idempotency_key=f"{arm}-{key}"))
        status = eval_api.get_run_status(run.run_uuid)
        assert status.execution_status == "completed"
        assert status.duration_sec > 600 and status.token_usage.input_tokens > 1000
        assert status.host_receipt_version == "1.0"
        if source:
            (observed,) = status.actual_case_sources
            assert observed["case_source_id"] == source
            if source == "bwd-kb":
                assert observed["source_lineage_id"] == f"lin_unk_{key}"
                assert observed["snapshot_id"] == "kb1"
            else:
                assert observed.get("source_lineage_id") is None
        else:
            assert not status.actual_case_sources
        assert bool(status.fake_fix_findings) == (arm == "candidate")
