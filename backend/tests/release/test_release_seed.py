from fastapi.testclient import TestClient
from release_support import API, LOCAL, PROPOSAL, REVIEW, checked, evidence, fault, prepare
from seed_fixtures import run_seed
from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.apps.api.main import create_app
from bwd.kernel.models import Release


def test_seed_and_reset(demo_targets, tmp_path, monkeypatch):
    engine, _, _ = demo_targets
    repos = prepare(tmp_path, monkeypatch)

    def state():
        with Session(engine) as db:
            rows = db.scalars(select(Release).order_by(Release.release_id)).all()
            assert len(rows) >= 5 and all(
                r.status == "completed" and not r.pending_operation for r in rows
            )
            assert [r.release_kind for r in rows[:4]] == [
                "kb_cold_start",
                "standard",
                "standard",
                "rollback",
            ]
            assert rows[3].precondition_receipt_json["reverted_release_id"] == "rel-003"
            return [(r.release_id, r.target_skill_version, r.target_snapshot_id) for r in rows]

    initial = state()
    for args in ((), ("--reset",)):
        if args:
            with TestClient(create_app(), headers=REVIEW) as client:
                fault(client, "timeout_and_query_fails")
                pending = checked(
                    client.post(
                        API,
                        json=dict(
                            release_kind="standard",
                            skill_id=LOCAL,
                            batch_run_id="demo-gate-11b",
                            proposal_ids=[PROPOSAL],
                        ),
                    )
                )
                assert pending["status"] == "PENDING_MANUAL_CONFIRM"
        run = run_seed(repos, *args)
        assert run.returncode == 0, run.stderr
        assert state() == initial
    with TestClient(create_app(), headers=REVIEW) as client:
        live = checked(client.get(API + "/active"))
        assert len(live["skills"]) >= 2
        available = checked(client.get(API + "/eligibility?batch_run_id=demo-gate-11b"))
        assert available["eligible"], available
        evidence("seed-report", history=initial, active=live, eligibility=available)
