"""Interleave a real S8b candidate build with the last online step of a release."""

import difflib
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

import pytest
from release_support import (
    API,
    PAUSED,
    PROPOSAL,
    REVIEW,
    active,
    checked,
    evidence,
    release_template,
    standard,
)
from sqlalchemy import Engine, event, select, text
from sqlalchemy.orm import Session

from bwd.adapters.mock.platform_a import PlatformAMock
from bwd.apps import bootstrap
from bwd.domains.workbench import facade as workbench
from bwd.kernel.errors import ConflictError
from bwd.kernel.models import (
    ImprovementProposal,
    KbSnapshot,
    Release,
    S8CheckReceipt,
    SyncCursor,
)
from bwd.kernel.settings import Settings

__all__ = ["release_template", "standard"]
WB = workbench.WORKBENCH_LOCK
COMPOSE = "bwd:kb:compose"
LOCKS = text("""
    SELECT pid, CASE WHEN objid = hashtext(:wb)::oid THEN :wb ELSE :kb END AS name,
           granted, pg_blocking_pids(pid) AS blocked_by
    FROM pg_locks
    WHERE locktype = 'advisory' AND objsubid = 1
      AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
      AND objid IN (hashtext(:wb)::oid, hashtext(:kb)::oid)
""")


def locks(engine):
    with engine.connect() as observer:
        return [dict(row) for row in observer.execute(LOCKS, {"wb": WB, "kb": COMPOSE}).mappings()]


def approved_kb_change(engine, client):
    # Use the default Skill so S8b never needs the Local Skill's proposal row.
    repo = "bwd-kb-alpha"
    with Session(engine) as db:
        base = db.get_one(SyncCursor, "kb.compose").cursor
        pin = db.get_one(KbSnapshot, base).repo_commits[repo]["commit_sha"]
    files = bootstrap.build_kb_git(Settings()).read_tree(repo, pin)
    path, blob = next((p, b) for p, b in files.items() if p.endswith("PIT-0001.md"))
    old = blob.content.decode()
    change = difflib.unified_diff(
        old.splitlines(True),
        (old + "\n核验构建日志。\n").splitlines(True),
        "a/" + path,
        "b/" + path,
    )
    url = "/api/v1/workbench/proposals"
    proposal = checked(
        client.post(
            url,
            json=dict(
                target_repo=repo,
                target_files=[path],
                base_version=pin,
                revision_reason="Verify build logs",
                git_diff_text="".join(change),
            ),
        )
    )
    key = proposal["proposal_id"]
    checked(
        client.post(
            f"{url}/{key}/review",
            json=dict(
                action="approve",
                expected_diff_sha256=proposal["diff_sha256"],
                expected_s8a_receipt_id=proposal["s8a_receipt_id"],
            ),
        )
    )
    return key


def prepare(engine, client, body, rollback, path):
    url, request = API, body
    if rollback:
        row = checked(client.post(API, json=body))
        url, request = f"{API}/{row['release_id']}/rollback", {"rollback_kb": True}
    if path == "direct":
        return url, request, "rollback_to_version" if rollback else "upload_and_activate"
    hook = "revert_released" if rollback else "mark_released"
    if path == "resume":
        with patch.object(workbench, hook, side_effect=RuntimeError), pytest.raises(RuntimeError):
            client.post(url, json=request)
        with Session(engine) as db:
            key = db.scalars(select(Release.release_id).filter_by(status="kb_switched")).one()
        return f"{API}/{key}/resume", None, "get_active_version"
    with patch.object(workbench, hook, side_effect=ConflictError("interrupted")):
        row = checked(client.post(url, json=request))
    assert row["status"] == PAUSED
    return (
        f"{API}/{row['release_id']}/manual-confirm",
        {"action": "complete_release"},
        "get_active_version",
    )


def wait_at(barrier, task):
    deadline = monotonic() + 30
    while not barrier.wait(0.02):
        if task.done():
            pytest.fail(f"Expected rendezvous before {task.result()}")
        assert monotonic() < deadline, "Timed out reaching the lock boundary"


def wait_for_workbench(engine):
    deadline = monotonic() + 15
    while monotonic() < deadline:
        rows = locks(engine)
        for row in rows:
            if row["name"] == WB and not row["granted"] and row["blocked_by"]:
                return row, rows
        sleep(0.01)
    pytest.fail(f"No release waiting for S8b's workbench lock: {rows}")


@pytest.mark.parametrize("rollback", [False, True], ids=["publish", "rollback"])
@pytest.mark.parametrize("path", ["direct", "resume", "manual-confirm"])
def test_s8b_lock_order(standard, monkeypatch, path, rollback):
    engine, client, body = standard
    url, request, last_call = prepare(engine, client, body, rollback, path)
    key = approved_kb_change(engine, client)
    who = bootstrap.build_auth(Settings()).resolve_caller(REVIEW)
    proposals = bootstrap.build_proposals(Settings(), engine=engine)
    online, composing, proceed = Event(), Event(), Event()
    calls, trace = [], {}
    label = f"{'rollback' if rollback else 'publish'}-{path}"

    def wrap(name):
        original = getattr(PlatformAMock, name)

        def call(*args, **kwargs):
            held = locks(engine)
            calls.append({"method": name, "locks": held})
            assert not held, f"Release held a coordination lock during Platform A {name}: {held}"
            result = original(*args, **kwargs)
            if name == last_call:
                online.set()
                assert composing.wait(35)
            return result

        return call

    for name in ("get_active_version", "upload_and_activate", "rollback_to_version"):
        monkeypatch.setattr(PlatformAMock, name, wrap(name))

    def before_compose(conn, cursor, statement, params, context, many):
        if "pg_advisory_lock(" in statement and COMPOSE in params.values():
            # Only S8b uses this session lock. Bound the otherwise undetectable cycle
            # on this one connection, even if the implementation regresses.
            cursor.execute("SET LOCAL lock_timeout = '2s'")
            trace["kb_pid"] = conn.connection.driver_connection.info.backend_pid
            composing.set()
            assert proceed.wait(20)

    def after_compose(conn, cursor, statement, params, context, many):
        if "pg_advisory_xact_lock(" in statement and COMPOSE in params.values():
            trace["completion_locks"] = locks(engine)

    event.listen(Engine, "after_cursor_execute", after_compose)
    event.listen(engine, "before_cursor_execute", before_compose)
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            release = workers.submit(client.post, url, json=request)
            try:
                wait_at(online, release)
                verify = workers.submit(proposals.verify, who, (key,))
                wait_at(composing, verify)
                waiter, rows = wait_for_workbench(engine)
                trace.update(
                    release_pid=waiter["pid"], workbench_pid=waiter["blocked_by"][0], locks=rows
                )
                assert len({trace["kb_pid"], trace["workbench_pid"], trace["release_pid"]}) == 3
                proceed.set()
                # In the old order A waits on B's workbench lock while B calls
                # C synchronously and C waits on A's compose lock.
                if any(r["name"] == COMPOSE for r in rows):
                    until = monotonic() + 1.5
                    while monotonic() < until:
                        sample = locks(engine)
                        if any(
                            r["pid"] == trace["kb_pid"] and trace["release_pid"] in r["blocked_by"]
                            for r in sample
                        ):
                            trace["cycle"] = sample
                            break
                        sleep(0.01)
                candidate = verify.result(timeout=30)
                result = checked(release.result(timeout=30))
            finally:
                proceed.set()
                composing.set()
    finally:
        event.remove(engine, "before_cursor_execute", before_compose)
        event.remove(Engine, "after_cursor_execute", after_compose)
        trace["remaining_locks"] = locks(engine)
        evidence("locks-" + label, calls=calls, **trace)
    assert not trace["remaining_locks"] and "cycle" not in trace
    assert not any(r["name"] == COMPOSE for r in rows)
    assert {
        row["name"]
        for row in trace["completion_locks"]
        if row["pid"] == trace["release_pid"] and row["granted"]
    } == {WB, COMPOSE}
    target = body["expected_old_snapshot_id" if rollback else "target_snapshot_id"]
    assert result["status"] == "completed" and result["pending_operation"] is None
    assert result["kb_switch_receipt"]["target"] == target == active(engine)
    with Session(engine) as db:
        assert db.get_one(SyncCursor, "kb.compose").cursor == target
        assert db.get_one(ImprovementProposal, PROPOSAL).status == (
            "s8b_verified" if rollback else "released"
        )
        assert db.get_one(ImprovementProposal, key).status == "s8b_verified"
        assert db.get_one(S8CheckReceipt, candidate.receipt_id).check_summary_json["passed"]
        assert db.get_one(KbSnapshot, candidate.candidate_snapshot_id).build_status == "ready"
        assert not db.scalar(
            text("""
            SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()
              AND pid<>pg_backend_pid() AND state LIKE 'idle in transaction%'
        """)
        )
    evidence("locks-" + label, calls=calls, **trace, release=result, s8b=candidate.model_dump())
