import pytest
from s8_fixtures import candidate, checked
from skill_fixtures import DEFAULT, EVAL, SKILLS, exchange
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_tiered import add, submission

from bwd.adapters.mock.eval_service_mock import EvalServiceMock
from bwd.apps.bootstrap import build_evaluation
from bwd.apps.s8_gate import bind_candidate
from bwd.domains.evaluation.facade import BatchInput
from bwd.domains.workbench.facade import Candidate
from bwd.kernel.models.evaluation import EvalBatchManifest
from bwd.kernel.models.legacy_eval import EvalRun
from bwd.kernel.settings import Settings


def stored_runs(engine, batch):
    with Session(engine) as db:
        rows = db.execute(select(EvalRun.arm, EvalRun.run_uuid).filter_by(batch_run_id=batch)).all()
    runs = dict(rows)
    assert len(runs) == len(rows), "Duplicate trial rows for an arm"
    return runs


@pytest.mark.parametrize("interrupted", [False, True], ids=["completed", "partial"])
def test_replay_after_suite_removal_uses_frozen_trials(
    http, s8_repos, engine, monkeypatch, snapshot, interrupted
):
    receipt = candidate(http, s8_repos)
    add(http, "frozen-sample")
    ds = checked(http.post(EVAL + "/datasets/freeze", json={"dataset_version": "frozen-ds"}))
    batch = "frozen-batch"
    url = EVAL + "/batches"
    body = submission(ds, receipt, batch)
    if interrupted:
        trigger = EvalServiceMock.trigger_run

        def lose_ack(service, request):
            trigger(service, request)
            raise ConnectionError("lost first committed trial acknowledgement")

        with monkeypatch.context() as lost:
            lost.setattr(EvalServiceMock, "trigger_run", lose_ack)
            with pytest.raises(ConnectionError, match="lost first committed trial"):
                http.post(url, json=body)
    else:
        checked(http.post(url, json=body))
    before = stored_runs(engine, batch)
    assert len(before) == (1 if interrupted else 2)
    frozen = checked(http.get(url + "/" + batch))
    assert (
        frozen["selection_policy_json"]["policy_version"] == "v2"
        and frozen["total_executions"] == 2
    )
    checked(
        http.patch(
            f"{SKILLS}/{DEFAULT}",
            json={
                "eval_dir": None,
                "verified_eval_ref": None,
                "sealed_evidence_path": None,
            },
        )
    )

    mismatch = http.post(url, json=body | {"gate_rule_version": "changed"})
    assert mismatch.status_code == 409 and stored_runs(engine, batch) == before
    wrong_skill = http.post(url, json=body | {"skill_id": "different-skill"})
    assert wrong_skill.status_code == 409 and "different Skill" in wrong_skill.json()["message"]
    assert stored_runs(engine, batch) == before
    new = http.post(url, json=body | {"batch_run_id": "new-without-suite"})
    assert new.status_code == 409 and not stored_runs(engine, "new-without-suite")
    with Session(engine) as db:
        assert db.get(EvalBatchManifest, "new-without-suite") is None

    retried = http.post(url, json=body)
    assert retried.status_code == 200, retried.text
    after = stored_runs(engine, batch)
    assert set(after) == {"baseline", "candidate"} and before.items() <= after.items()
    assert "different submission" in mismatch.json()["message"]
    assert all(
        retried.json()[k] == frozen[k]
        for k in (
            "created_at",
            "frozen_samples",
            "selection_policy_json",
            "s8b_receipt_id",
            "candidate_skill_ref",
        )
    )
    assert http.post(url, json=body).status_code == 200 and stored_runs(engine, batch) == after
    snapshot(
        "replay-" + ("partial" if interrupted else "completed"),
        {
            "before": before,
            "after": after,
            "retry": exchange(retried),
            "mismatch": exchange(mismatch),
            "wrong_skill": exchange(wrong_skill),
            "new": exchange(new),
            "new_trials": 0,
        },
    )


def test_seed_recording_cannot_be_replayed_through_http_after_suite_removal(
    http, engine, s8_repos, snapshot
):
    receipt = candidate(http, s8_repos)
    add(http, "legacy-sample")
    ds = checked(
        http.post(EVAL + "/datasets/freeze", json={"dataset_version": "demo-gate-policy-v1"})
    )
    key = "demo-gate-09"
    body = submission(ds, receipt, key)
    domain = build_evaluation(Settings(), engine=engine, service_engine=engine)
    record = domain.restore_demo_recording(
        bind_candidate(BatchInput.model_validate(body), Candidate.model_validate(receipt))
    )
    assert record.selection_policy_json is None
    before = stored_runs(engine, key)
    assert len(before) == 2
    checked(
        http.patch(
            f"{SKILLS}/{DEFAULT}",
            json={
                "eval_dir": None,
                "verified_eval_ref": None,
                "sealed_evidence_path": None,
            },
        )
    )
    res = http.post(EVAL + "/batches", json=body)
    assert res.status_code == 409 and "Historical recording" in res.json()["message"]
    assert stored_runs(engine, key) == before
    snapshot("historical-replay-denied", {"response": exchange(res), "preserved": before})
