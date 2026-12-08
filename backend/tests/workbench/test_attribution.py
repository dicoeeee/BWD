from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from workbench_fixtures import API, WEEK, card, classification, evidence_text, task

from bwd.kernel.models import AttributionCard, HealingTask, MrBackfillEvent, ProblemPattern


def test_25_tasks_only_ten_agent_attributions_and_late_diff_invalidates(
    board, engine, agent, storage
):
    with Session(engine) as db, db.begin():
        task(db, "template", days=-7)
    board.run_week("2026-W47")
    with Session(engine) as db, db.begin():
        source = card(db, "template")
        source.human_audit_accurate = True
        template_id = source.card_id
        for i in range(15):
            task(db, f"reuse-{i}", fp="compiler   incompatible")
        for i in range(10):
            task(db, f"new-{i}", fp=f"different tool {i}")
    agent.attributions.clear()
    board.run_week(WEEK)
    assert len(agent.attributions) == 10
    with Session(engine) as db, db.begin():
        for i in range(15):
            current = card(db, f"reuse-{i}")
            assert current.reused_from_card_id == template_id
            assert current.healing_task_id in evidence_text(current)
            assert "template" not in evidence_text(current)
        uri = storage.put_bytes("mr/second.diff", b"-wrong workaround\n+fix actual ABI")
        db.add(
            MrBackfillEvent(
                healing_task_id="reuse-0",
                repo_id="repo",
                mr_iid="1",
                mr_ref="repo!1",
                human_net_diff_uri=uri,
            )
        )
    agent.attributions.clear()
    board.run_week(WEEK)
    assert len(agent.attributions) == 1 and "fix actual ABI" in agent.attributions[0]
    with Session(engine) as db:
        updated = card(db, "reuse-0")
        assert updated.reused_from_card_id is None and uri in evidence_text(updated)


@pytest.mark.parametrize("grade", [None, False])
def test_only_accurate_templates_and_matching_core_context(board, engine, agent, grade):
    with Session(engine) as db, db.begin():
        task(db, "ordinary", days=-7)
        task(db, "weak", days=-7, fp="uncertain-tool")
    board.run_week("2026-W47")
    with Session(engine) as db, db.begin():
        card(db, "ordinary").human_audit_accurate = grade
        card(db, "weak").human_audit_accurate = True
        for key, args in {
            "ungraded": {},
            "new-version": {"version": "v2"},
            "other-outer": {"final": "success"},
            "other-route": {"disposition": "case_lookup_only"},
            "signal": {"tags": ["TIMEOUT_FAIL"]},
            "weak-again": {"fp": "uncertain-tool"},
        }.items():
            task(db, key, **args)
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        assert not db.scalar(
            select(func.count())
            .select_from(AttributionCard)
            .where(AttributionCard.reused_from_card_id.is_not(None))
        )
        card(db, "ordinary").human_audit_accurate = True
        for key, args in {
            "version2": {"version": "v2"},
            "outer2": {"final": "skip"},
            "tag2": {"tags": ["UNRESOLVED"]},
            "route2": {"disposition": "case_lookup_only"},
        }.items():
            task(db, key, **args)
    board.run_week(WEEK)
    with Session(engine) as db:
        assert all(
            card(db, k).reused_from_card_id is None
            for k in ("version2", "outer2", "tag2", "route2", "weak-again")
        )


def test_latest_valid_round_multi_object_and_confirmed_force_majeure(
    board, engine, http, collector
):
    from bwd.adapters.mock.auth import MockHeaderAuth
    from bwd.domains.collector.facade import DetailFilter

    with Session(engine) as db, db.begin():
        task(db, "many", rounds=3, category=None)
        for n, obj, cat in [(1, 1, "old"), (2, 2, "other"), (2, 1, "main"), (3, 1, "")]:
            classification(db, "many", n, obj, cat)
        task(db, "timeout", category=None, scheduler="timeout_30m", tags=["TIMEOUT_FAIL"])
        task(db, "infra", scheduler="infra_error")
        task(db, "permission", category="permission_denied")
        task(db, "flaky", category="confirmed_flaky")
    board.run_week(WEEK)
    sample = http.get(API + "/audit-sample").json()["items"]
    assert {c["healing_task_id"] for c in sample} == {"many", "timeout"}
    by_id = {c["healing_task_id"]: c for c in sample}
    assert by_id["many"]["primary_category"] == "main"
    assert set(by_id["many"]["all_categories"]) == {"old", "main", "other"}
    caller = MockHeaderAuth().resolve_caller({"x-bwd-user": "alpha"})
    detail = collector.get_task(caller, "many", DetailFilter()).attribution_card
    assert set(detail.all_categories) == set(by_id["many"]["all_categories"])
    assert by_id["timeout"]["primary_category"] == "分类待定"
    weekly = http.get(API + "/overview/weekly").json()
    assert weekly["task_count"] == 5
    assert weekly["excluded_counts"] == {"infra": 1, "permission": 1, "flaky": 1}


def test_distinct_tasks_window_and_concurrent_first_threshold(board, engine, agent):
    with Session(engine) as db, db.begin():
        task(db, "expired", days=-22)
        task(db, "oldest", days=-21, rounds=3)
    board.run_week("2026-W44")
    board.run_week("2026-W45")
    with Session(engine) as db, db.begin():
        assert not db.scalars(select(ProblemPattern)).all()
        task(db, "second")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        assert card(db, "second").pattern_id is None
        task(db, "third", days=6)
    barrier = Barrier(2)

    def run(_):
        barrier.wait(timeout=10)
        board.run_week(WEEK)

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(run, range(2)))
    board.run_week(WEEK)
    with Session(engine) as db:
        p = db.scalars(select(ProblemPattern)).one()
        assert p.occurrences_4w == 3
        assert all(card(db, k).pattern_id == p.pattern_id for k in ("oldest", "second", "third"))
        assert card(db, "expired").pattern_id is None
        assert db.scalar(select(func.count()).select_from(HealingTask)) == 4
    assert agent.matches
    board.run_week("2026-W49")
    with Session(engine) as db:
        assert db.scalars(select(ProblemPattern.occurrences_4w)).one() == 2


def test_semantic_rejection_does_not_form_pattern(board, engine, agent):
    agent.confirm = False
    with Session(engine) as db, db.begin():
        for i in range(4):
            task(db, str(i))
    board.run_week(WEEK)
    assert agent.matches
    with Session(engine) as db:
        assert not db.scalars(select(ProblemPattern)).all()


def test_revoked_grade_and_changed_source_invalidate_ungraded_reuses(board, engine, agent):
    with Session(engine) as db, db.begin():
        task(db, "original", days=-7)
    board.run_week("2026-W47")
    with Session(engine) as db, db.begin():
        card(db, "original").human_audit_accurate = True
        task(db, "copy")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        assert card(db, "copy").reused_from_card_id == card(db, "original").card_id
        card(db, "original").human_audit_accurate = False
    agent.attributions.clear()
    board.run_week(WEEK)
    assert len(agent.attributions) == 1
    with Session(engine) as db:
        assert card(db, "copy").reused_from_card_id is None


def test_mixed_failures_and_suspected_flaky_stay_eligible(board, engine, http):
    with Session(engine) as db, db.begin():
        task(db, "mixed", category="permission_denied")
        classification(db, "mixed", 1, 2, "compile")
        task(db, "suspected", category="flaky/suspected")
        task(db, "confirmed", category="flaky/confirmed")
    board.run_week(WEEK)
    sample = http.get(API + "/audit-sample").json()
    assert {r["healing_task_id"] for r in sample["items"]} == {"mixed", "suspected"}


def test_missing_repro_metadata_does_not_reuse_a_common_log_banner(board, engine, storage):
    from bwd.kernel.models import HealingRound

    for key, message, day, week in [
        ("source", "ABI mismatch", -7, "2026-W47"),
        ("other", "missing generated file", 0, WEEK),
    ]:
        with Session(engine) as db, db.begin():
            task(db, key, days=day).repro_env_meta = None
            row = db.get_one(HealingRound, (key, 1))
            uri = storage.put_bytes(f"logs/{key}", f"Starting compile\nerror: {message}\n".encode())
            row.artifacts_uris, row.parsed_report_sections = {"failure_log": uri}, None
        board.run_week(week)
        with Session(engine) as db, db.begin():
            current = card(db, key)
            assert message in current.error_fingerprint
            assert current.reused_from_card_id is None
            current.human_audit_accurate = True
