from datetime import timedelta

import pytest
from skill_fixtures import DEFAULT
from sqlalchemy.orm import Session

from bwd.domains.collector._internal.signals import objective_tags
from bwd.kernel.enums import EntryScenario, OuterFinalStatus
from bwd.kernel.models import HealingRound, HealingTask, MrBackfillEvent
from bwd.ports.ba import BaRound


@pytest.mark.parametrize("empty", [None, "", " \t\u3000\n"], ids=["null", "empty", "whitespace"])
def test_no_receipt_clears_previous_status_and_cannot_reuse_orphan_status(
    ba, collector, engine, snapshot, empty
):
    bundle = ba.get_task_bundle("demo-alpha")
    task_id = bundle.task.healing_task_id
    base = bundle.rounds[0].model_dump(
        mode="json", exclude={"outer_verify_run_id", "outer_verify_status"}
    )

    def ingest(day, final, **fields):
        task = bundle.task.model_copy(
            update=dict(
                entry_scenario=EntryScenario.VERSION_PIPELINE,
                mr_iid=None,
                mr_ref=None,
                ba_updated_at=bundle.task.ba_updated_at + timedelta(days=day),
                outer_final_status=OuterFinalStatus(final),
            )
        )
        ba.publish(
            bundle.model_copy(
                update=dict(
                    task=task,
                    skill_id=DEFAULT,
                    rounds=(BaRound.model_validate(base | fields),),
                )
            )
        )
        collector.sync_ba()
        with Session(engine) as db:
            r = db.get_one(HealingRound, (task_id, 1))
            assert db.get(MrBackfillEvent, task_id) is None
            return (
                r.outer_verify_run_id,
                r.outer_verify_status,
                db.get_one(HealingTask, task_id).signal_tags,
            )

    first = ingest(10, "success", outer_verify_run_id="A", outer_verify_status="success")
    assert first[:2] == ("A", "success") and "SINGLE_ROUND_CLEAN_PASS" in first[2]
    cleared = ingest(11, "no_receipt", outer_verify_run_id=empty)
    stale = ingest(12, "no_receipt", outer_verify_run_id=empty, outer_verify_status="success")
    sparse = ingest(13, "no_receipt", outer_verify_status="success")
    for row in (cleared, stale, sparse):
        assert (row[:2], "SINGLE_ROUND_CLEAN_PASS" in row[2]) == ((None, None), False)
    renewed = ingest(14, "success", outer_verify_run_id="B", outer_verify_status="success")
    assert renewed[:2] == ("B", "success") and "SINGLE_ROUND_CLEAN_PASS" in renewed[2]
    if empty and empty.isspace():
        snapshot(
            "whitespace-outer-receipt",
            dict(first=first, cleared=cleared, stale=stale, sparse=sparse, renewed=renewed),
        )


@pytest.mark.parametrize("status", ["success", "failed"])
def test_archived_blank_id_cannot_supply_s2_evidence(status):
    # Historical rows can still have an unnormalised ID and a status from the port.
    row = HealingRound(
        round_no=1,
        agent_report_outcome="local_verified",
        scheduler_exit_reason="timeout_30m",
        outer_verify_status=status,
        case_access_records=[],
    )
    for final in ("no_receipt", "success", "failed"):
        for key in (None, "", " \t\u3000\n"):
            row.outer_verify_run_id = key
            assert objective_tags(final, "extracted", [row], [], require_outer_receipt=True) == []
