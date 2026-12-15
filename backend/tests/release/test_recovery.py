import json
import subprocess
import sys
from unittest.mock import patch

import pytest
from release_support import (
    API,
    PAUSED,
    PROPOSAL,
    active,
    checked,
    evidence,
    fault,
    refs,
    release_template,
    standard,
)
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from bwd.adapters.mock.platform_a import PlatformAMock
from bwd.kernel.models import ImprovementProposal, KbSnapshot, Release

__all__ = ["standard", "release_template"]


def rollback_url(row):
    return f"{API}/{row['release_id']}/rollback"


@pytest.mark.parametrize("operation", ["activate", "rollback"])
@pytest.mark.parametrize("action", ["complete_release", "rollback_compensate"])
def test_manual_gate(standard, operation, action):
    engine, client, body = standard
    initial = refs(engine)
    url = API
    if operation == "rollback":
        url = rollback_url(checked(client.post(API, json=body)))
        body = {}
    fault(client, "timeout_and_query_fails")
    pending = checked(client.post(url, json=body))
    assert pending["status"] == PAUSED and pending["pending_operation"] == operation
    detail = f"{API}/{pending['release_id']}"
    confirm = detail + "/manual-confirm"
    assert client.post(confirm, json={"action": action}).status_code == 409
    complete = action == "complete_release"
    goal = pending["precondition_receipt_json"]["post" if complete else "pre"]
    verification = dict(
        active_version=goal["skill_version"],
        active_enterprise_bundle_sha256=goal["enterprise_bundle_sha256"],
        in_flight=False,
    )
    request = dict(action=action, verified_platform=verification)
    wrong = request | {"verified_platform": verification | {"active_version": "other"}}
    assert client.post(confirm, json=wrong).status_code == 409
    result = checked(client.post(confirm, json=request), operation + "-" + action)
    assert result["status"] == ("completed" if complete else "rolled_back_manual")
    assert result["manual_decision_by"] == "reviewer" and result["pending_operation"] is None
    assert active(engine) == goal["snapshot_id"]
    assert checked(client.post(confirm, json=request)) == result
    assert checked(client.get(detail), operation + "-" + action + "-readback") == result
    other = "rollback_compensate" if complete else "complete_release"
    assert client.post(confirm, json={"action": other}).status_code == 409
    released = (operation == "activate") == complete
    assert (refs(engine) != initial) == released
    with Session(engine) as db:
        assert db.get_one(ImprovementProposal, PROPOSAL).status == (
            "released" if released else "s8b_verified"
        )


class Crash(Exception):
    pass


@pytest.mark.parametrize("stage", ["pending", "kb_switched", "after_rollback"])
def test_resume(standard, stage):
    from bwd.domains.release.facade import Releases

    engine, client, body = standard
    initial = refs(engine)
    url = API
    request = body
    rollback = stage == "after_rollback"
    if rollback:
        url = rollback_url(checked(client.post(API, json=body)))
        request = {}
    real = PlatformAMock.rollback_to_version

    def after(*args):
        real(*args)
        raise Crash()

    failure = (
        patch.object(Releases, "_drive", side_effect=Crash)
        if stage == "pending"
        else patch.object(PlatformAMock, "rollback_to_version", after)
        if rollback
        else patch.object(PlatformAMock, "upload_and_activate", side_effect=Crash)
    )
    with failure, pytest.raises(Crash):
        client.post(url, json=request)
    with Session(engine) as db:
        row = db.scalars(select(Release).where(Release.pending_operation.is_not(None))).one()
        assert row.status == ("kb_switched" if rollback else stage)
        resume = f"{API}/{row.release_id}/resume"
    # An independent application process sees the durable exclusion, even after a crash.
    program = """
import sys,json
from fastapi.testclient import TestClient
from bwd.apps.api.main import create_app
with TestClient(create_app(),headers={'x-bwd-user':'reviewer'}) as c:
    assert c.post('/api/v1/releases',json=json.loads(sys.argv[1])).status_code==409
"""
    subprocess.run([sys.executable, "-c", program, json.dumps(body)], check=True)
    with patch.object(PlatformAMock, "rollback_to_version", side_effect=AssertionError):
        result = checked(client.post(resume), stage)
    assert result["status"] == "completed" and (initial == refs(engine)) == rollback
    assert active(engine) == body["expected_old_snapshot_id" if rollback else "target_snapshot_id"]
    assert client.post(resume).status_code == 409


def test_rollback_resume_queries_before_retry(standard):
    engine, client, body = standard
    refs_before = refs(engine)
    first = checked(client.post(API, json=body))
    with (
        patch.object(PlatformAMock, "rollback_to_version", side_effect=Crash),
        pytest.raises(Crash),
    ):
        client.post(rollback_url(first))
    with Session(engine) as db:
        row = db.scalars(select(Release).filter_by(pending_operation="rollback")).one()
        url = f"{API}/{row.release_id}/resume"
    trace = []
    get, undo = PlatformAMock.get_active_version, PlatformAMock.rollback_to_version

    def query(self, name):
        trace.append(("get", name))
        return get(self, name)

    def rollback(self, name, *args):
        trace.append(("rollback", name))
        return undo(self, name, *args)

    with (
        patch.object(PlatformAMock, "get_active_version", query),
        patch.object(PlatformAMock, "rollback_to_version", rollback),
    ):
        result = checked(client.post(url), "conditional-rollback")
    name = first["precondition_receipt_json"]["platform_a_name"]
    assert trace == [("get", name), ("rollback", name)]
    assert result["status"] == "completed" and refs(engine) == refs_before


def test_atomic_notification_recovery(standard):
    from bwd.domains.workbench import facade

    engine, client, body = standard
    before = refs(engine)
    with patch.object(facade, "mark_released", side_effect=Crash), pytest.raises(Crash):
        client.post(API, json=body)
    with Session(engine) as db:
        row = db.scalars(select(Release).filter_by(pending_operation="activate")).one()
        assert row.status == "kb_switched" and row.activated_at is None
        assert db.get_one(ImprovementProposal, PROPOSAL).status == "s8b_verified"
        assert refs(engine) == before
        url = f"{API}/{row.release_id}/resume"
    with patch.object(PlatformAMock, "upload_and_activate", side_effect=AssertionError):
        assert checked(client.post(url))["status"] == "completed"
    assert refs(engine) != before


def test_matched_package_switches_only_kb(standard):
    from release_support import LOCAL

    from bwd.apps import bootstrap
    from bwd.kernel.models import EvalBatchManifest
    from bwd.kernel.settings import Settings
    from bwd.ports.platform_a import PlatformAActiveState

    engine, client, body = standard
    with Session(engine) as db:
        b = db.get_one(EvalBatchManifest, "release-12")
        request = dict(
            batch_run_id="same-package",
            skill_id=LOCAL,
            baseline_snapshot_id=b.baseline_snapshot_id,
            baseline_skill_ref=b.candidate_skill_ref,
            candidate_skill_ref=b.candidate_skill_ref,
            s8b_receipt_id=b.s8b_receipt_id,
            dataset_version=b.dataset_version,
            dataset_manifest_sha256=b.dataset_manifest_sha256,
            gate_rule_version="v2",
            optimization_goal="efficiency",
            rules=b.tag_query_rules,
        )
    assert checked(client.post("/api/v1/eval/batches", json=request))["gate_status"] == "PASS"
    state = PlatformAActiveState(
        active_version=body["target_skill_version"],
        active_enterprise_bundle_sha256=body["target_enterprise_bundle_sha256"],
    )
    bootstrap.seed_platform(Settings(), {LOCAL: state}, True)
    body["batch_run_id"] = "same-package"
    with patch.object(PlatformAMock, "upload_and_activate", side_effect=AssertionError):
        assert client.post(API, json=body | {"is_kb_only": False}).status_code == 409
        assert active(engine) == body["expected_old_snapshot_id"]
        row = checked(client.post(API, json=body), "same-package")
    assert row["status"] == "completed" and row["is_kb_only"]
    assert active(engine) == body["target_snapshot_id"]


def test_confirm_cannot_override_a_live_query(standard):
    engine, client, body = standard
    fault(client, "timeout_and_in_flight_old")
    row = checked(client.post(API, json=body))
    goal = row["precondition_receipt_json"]["post"]
    payload = dict(
        action="complete_release",
        verified_platform=dict(
            active_version=goal["skill_version"],
            active_enterprise_bundle_sha256=goal["enterprise_bundle_sha256"],
            in_flight=False,
        ),
    )
    url = f"{API}/{row['release_id']}"
    assert client.post(url + "/manual-confirm", json=payload).status_code == 409
    assert checked(client.get(url))["status"] == PAUSED
    assert active(engine) == body["target_snapshot_id"]


def skill_only(engine, body):
    with Session(engine) as db, db.begin():
        target = body["target_snapshot_id"]
        db.execute(update(KbSnapshot).values(is_active_release=False))
        db.get_one(KbSnapshot, target).is_active_release = True
    body.update(batch_run_id="demo-gate-11b", kb_changed=False, expected_old_snapshot_id=target)


def test_skill_only_interrupted_upload_holds_lock(standard):
    from bwd.kernel.errors import PlatformATimeoutError

    engine, client, body = standard
    skill_only(engine, body)
    fault(client, "timeout_and_in_flight_old")
    upload = PlatformAMock.upload_and_activate

    def crash_after_upload(*args):
        with pytest.raises(PlatformATimeoutError):
            upload(*args)
        raise Crash()

    with (
        patch.object(PlatformAMock, "upload_and_activate", crash_after_upload),
        pytest.raises(Crash),
    ):
        client.post(API, json=body)
    with Session(engine) as db:
        key = db.scalars(select(Release.release_id).filter_by(status="pending")).one()
    with patch.object(PlatformAMock, "upload_and_activate", side_effect=AssertionError):
        paused = checked(client.post(f"{API}/{key}/resume"), "busy-interrupted-upload")
    assert paused["status"] == PAUSED and paused["pending_operation"] == "activate"
    assert client.post(API, json=body).status_code == 409


@pytest.mark.parametrize("stage", ["pending", "resume", "kb_switched", "skill_only"])
def test_busy_before_platform_call(standard, stage):
    from bwd.domains.release.facade import Releases

    engine, client, body = standard
    url = API
    if stage == "skill_only":
        skill_only(engine, body)
    old = active(engine)
    if stage == "resume":
        with patch.object(Releases, "_drive", side_effect=Crash), pytest.raises(Crash):
            client.post(API, json=body)
        with Session(engine) as db:
            key = db.scalars(select(Release.release_id).filter_by(status="pending")).one()
        url, body = f"{API}/{key}/resume", None
    query = PlatformAMock.get_active_version
    calls = []
    busy_at = {"resume": 1, "pending": 2, "skill_only": 2, "kb_switched": 3}[stage]

    def busy(self, name):
        calls.append(name)
        return query(self, name).model_copy(update={"in_flight": len(calls) == busy_at})

    with (
        patch.object(PlatformAMock, "get_active_version", busy),
        patch.object(PlatformAMock, "upload_and_activate", side_effect=AssertionError),
    ):
        response = client.post(url, json=body)
    assert len(calls) == busy_at
    evidence("busy-" + stage, status=response.status_code, response=response.json(), calls=calls)
    if stage == "kb_switched":
        assert checked(response)["status"] == PAUSED and active(engine) != old
        assert client.post(API, json=body).status_code == 409
        return
    assert response.status_code == 409 and active(engine) == old
    row = checked(client.get(API + "/" + response.json()["detail"]["release_id"]), stage + "-busy")
    assert row["status"] == "failed" and row["pending_operation"] is None
    assert not row["kb_switch_receipt"] and not row["platform_a_receipt"]
    assert [event["event_type"] for event in row["audit_events"]] == ["lock_acquired", "failed"]
    assert checked(client.post(API, json=standard[2]))["status"] == "completed"
