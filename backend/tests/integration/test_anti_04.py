"""Lost responses must never trigger speculative KB compensation."""

import logging
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from release_support import (
    API,
    LOCAL,
    PAUSED,
    PROPOSAL,
    REVIEW,
    active,
    checked,
    fault,
    refs,
    release_template,
    standard,
)
from sqlalchemy.orm import Session

from bwd.apps.api.main import create_app
from bwd.kernel.models import ImprovementProposal, ProblemPattern
from bwd.kernel.settings import Settings

__all__ = ["standard", "release_template"]


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("normal", "completed"),
        ("explicit_terminal_failure", "rolled_back_auto"),
        ("timeout_but_activated", "completed"),
        ("timeout_and_old_not_in_flight", "rolled_back_auto"),
        ("timeout_and_in_flight_old", PAUSED),
        ("timeout_and_digest_mismatch", PAUSED),
        ("timeout_and_query_fails", PAUSED),
        ("timeout_and_third_version", PAUSED),
    ],
)
def test_fault_matrix(standard, mode, expected):
    engine, client, body = standard
    fault(client, mode)
    before = refs(engine)
    old, new = body["expected_old_snapshot_id"], body["target_snapshot_id"]
    assert old != new and active(engine) == old
    with patch.object(logging.Logger, "error", autospec=True) as alert:
        result = checked(client.post(API, json=body), mode)
    assert result["status"] == expected
    assert result["skill_id"] == LOCAL
    events = [e["event_type"] for e in result["audit_events"]]
    assert events[:2] == ["lock_acquired", "kb_switched"]
    if mode.startswith("timeout"):
        assert "platform_a_timeout_queried" in events
    assert active(engine) == (old if expected == "rolled_back_auto" else new)
    if expected == PAUSED:
        assert result["pending_operation"] == "activate"
        assert events[-1] == "manual_confirm_paused"
        assert any(
            c.kwargs.get("extra", {}).get("release_id") == result["release_id"]
            for c in alert.call_args_list
        )
        assert client.post(API, json=body).status_code == 409
    else:
        assert result["pending_operation"] is None and result["completed_at"]
    with Session(engine) as db:
        p = db.get_one(ImprovementProposal, PROPOSAL)
        pattern = db.get_one(ProblemPattern, "PAT-release")
        if expected == "completed":
            assert result["activated_at"] and p.status == "released"
            assert pattern.status == "released_observing"
            assert pattern.linked_release_id == result["release_id"]
            assert all(x != y for x, y in zip(before, refs(engine), strict=True))
        else:
            assert p.status == "s8b_verified" and refs(engine) == before
    if expected == "rolled_back_auto":
        fault(client, "normal")
        assert checked(client.post(API, json=body))["status"] == "completed"


def test_task_pinned_across_activation(standard):
    from bwd.apps import bootstrap

    engine, client, body = standard
    kb = bootstrap.build_kb(Settings(), engine=engine)
    old = body["expected_old_snapshot_id"]
    with (
        patch.object(bootstrap, "build_kb", return_value=kb),
        TestClient(create_app(Settings(snapshot_id=old)), headers=REVIEW) as task,
    ):

        def read(http, n):
            return checked(
                http.post(
                    "/api/v1/kb/tools/read",
                    json=dict(
                        product="alpha",
                        node_ref="bwd-kb-alpha:PIT-0001",
                        run_id="task",
                        failure_object_key=str(n),
                    ),
                )
            )["snapshot_id"]

        assert read(task, 1) == old
        assert checked(client.post(API, json=body), "standard")["status"] == "completed"
        assert read(task, 2) == old
        assert read(client, 3) == body["target_snapshot_id"]
