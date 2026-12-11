"""A full freeze must observe one committed population and its matching admission facts."""

from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event, get_ident
from time import monotonic

import pytest
from eval_fixtures import REVIEWER, sample
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from bwd.adapters.mock.eval_service_mock import EvalServiceMock
from bwd.kernel.errors import ConflictError, NotFoundError
from bwd.kernel.models.legacy_eval import EvalSample
from bwd.kernel.settings import ROOT
from bwd.ports.eval_service import DatasetFreezeRequest, EvalSamplePatchRequest


@pytest.fixture
def service(engine, storage, tmp_path):
    api = EvalServiceMock(engine, storage, ROOT / "fixtures/mini_skill_repo", tmp_path, 4)
    api.upsert_sample(sample("A", status="active"), actor=REVIEWER)
    api.upsert_sample(sample("B", status="excluded"), actor=REVIEWER)
    return api


def members(release):
    return {(row.sample_id, row.sample_version) for row in release.sample_manifest}


@contextmanager
def freeze_before_excluding_a(engine, service):
    read_finished, writers_finished = Event(), Event()
    reader_pid = Future()

    def freeze():
        reader = get_ident()

        def identify_connection(conn):
            if get_ident() == reader:
                reader_pid.set_result(conn.connection.driver_connection.info.backend_pid)

        def pause_after_scan(conn, cursor, statement, parameters, context, executemany):
            if get_ident() == reader and "legacy_eval.eval_samples." in statement:
                read_finished.set()
                assert writers_finished.wait(15), "Timed out waiting for the writers to finish"

        event.listen(engine, "engine_connect", identify_connection)
        event.listen(engine, "after_cursor_execute", pause_after_scan)
        try:
            return service.freeze_dataset_release(DatasetFreezeRequest(dataset_version="during"))
        finally:
            event.remove(engine, "after_cursor_execute", pause_after_scan)
            event.remove(engine, "engine_connect", identify_connection)

    # Keep A active but locked while the full scan starts. PostgreSQL can either
    # return a snapshot immediately or wait on this row if the reader takes row locks.
    with ThreadPoolExecutor(max_workers=1) as workers, Session(engine) as excluding:
        a = excluding.get_one(EvalSample, "A", with_for_update=True)
        pending = workers.submit(freeze)
        try:
            pid = reader_pid.result(timeout=15)
            blocked_by_exclusion = text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:reader))")
            deadline = monotonic() + 15
            while not read_finished.wait(0.01):
                if excluding.scalar(blocked_by_exclusion, {"reader": pid}):
                    break
                if pending.done():
                    pending.result()
                    pytest.fail("Freeze finished without observing the sample scan")
                assert monotonic() < deadline, "Timed out waiting for the sample scan"

            yield pending
            a.status = "excluded"
            excluding.commit()
        finally:
            # Release the row lock and the buffered reader even if a test assertion fails.
            excluding.rollback()
            writers_finished.set()


def test_full_freeze_never_omits_both_exchanged_active_members(engine, service):
    service.upsert_sample(sample("C", status="active"), actor=REVIEWER)
    with freeze_before_excluding_a(engine, service) as pending:
        service.patch_sample("B", EvalSamplePatchRequest(status="active"), actor=REVIEWER)

    release = pending.result()
    assert members(release) in (
        {("A", 1), ("C", 1)},
        {("A", 1), ("B", 1), ("C", 1)},
        {("B", 1), ("C", 1)},
    )
    assert service.get_dataset_release("during") == release
    after = service.freeze_dataset_release(DatasetFreezeRequest(dataset_version="after"))
    assert members(after) == {("B", 1), ("C", 1)}


def test_full_freeze_does_not_borrow_repro_from_replacement_head(engine, service):
    production = sample("C", source_task_id="build-C")
    bad_meta = production.repro_env_meta.model_copy(
        update={"expected_failure_fingerprint": "other"}
    )
    service.upsert_sample(
        production.model_copy(update={"repro_env_meta": bad_meta}), actor=REVIEWER
    )
    assert not service.verify_sample_repro("C", 1).verified
    # An older writer left an invalid production version active without a passing receipt.
    with Session(engine) as db, db.begin():
        db.get_one(EvalSample, "C").status = "active"

    with freeze_before_excluding_a(engine, service) as pending:
        service.patch_sample("B", EvalSamplePatchRequest(status="active"), actor=REVIEWER)
        corrected = service.upsert_sample(production, actor=REVIEWER)
        assert corrected.sample_version == 2
        assert service.verify_sample_repro("C", 2).verified

    try:
        release = pending.result()
    except ConflictError as error:
        assert "repro" in str(error)
        with pytest.raises(NotFoundError):
            service.get_dataset_release("during")
    else:
        # Once C is valid, B has already been enabled. Between C's edit and
        # verification its v2 was briefly inactive while A and B were active.
        assert members(release) in (
            {("A", 1), ("B", 1)},
            {("A", 1), ("B", 1), ("C", 2)},
            {("B", 1), ("C", 2)},
        )
    after = service.freeze_dataset_release(DatasetFreezeRequest(dataset_version="after"))
    assert members(after) == {("B", 1), ("C", 2)}
