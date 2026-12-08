import hashlib
import json

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from workbench_fixtures import API, REVIEW, WEEK, card, pattern, task

from bwd.kernel.models import AttributionCard, MrBackfillEvent, RoundClassification


@pytest.mark.parametrize("accurate", [None, False, True])
def test_unchanged_low_confidence_preserves_analysis_audit_and_membership(
    board, engine, agent, monkeypatch, accurate
):
    original = agent.run_structured_task

    def varying(kind, *args, **kwargs):
        result = original(kind, *args, **kwargs)
        if kind == "attribution":
            result["root_cause"] = f"analysis {len(agent.attributions)}"
        return result

    monkeypatch.setattr(agent, "run_structured_task", varying)
    with Session(engine) as db, db.begin():
        task(db, "low", fp="uncertain-tool")
        pattern(db, "original-pattern", fp="uncertain-tool")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        row = card(db, "low")
        assert row.confidence == "low" and row.pattern_id == "original-pattern"
        row.human_audit_accurate = accurate
        row.human_audit_note = "人工核对" if accurate is not None else None
        before = (row.root_cause, row.pattern_id, row.human_audit_accurate, row.human_audit_note)
        task(db, "new", days=7, fp="uncertain-tool")
    agent.attributions.clear()
    board.run_week(WEEK)
    board.run_week("2026-W49")
    assert [json.loads(p)["task"]["healing_task_id"] for p in agent.attributions] == ["new"]
    with Session(engine) as db:
        row = card(db, "low")
        assert (
            row.root_cause,
            row.pattern_id,
            row.human_audit_accurate,
            row.human_audit_note,
        ) == before
        assert card(db, "new").reused_from_card_id is None


def test_numbered_profile_leaves_and_spaced_flaky_use_confirmed_causes(board, engine, http):
    with Session(engine) as db, db.begin():
        task(db, "numbered", category="Q1.1 权限缺失")
        task(db, "spaced", category="已确认 Flaky")
        task(db, "infra", category="B2.3 基础设施故障")
        task(db, "parsed", category="Q1.1")
        task(db, "other", category="Q1.2")
        task(db, "suspected", category="flaky/suspected")
        for key in ("parsed", "other"):
            row = db.scalars(select(RoundClassification).filter_by(healing_task_id=key)).one()
            # The collector stores numbered leaf codes and retains their names in final_path.
            row.final_path = "Q1 质量检查 → Q1.1 权限缺失；Q1.2 上传失败"
    board.run_week(WEEK)
    report = http.get(API + "/overview/weekly").json()
    assert report["excluded_counts"] == {"infra": 1, "permission": 2, "flaky": 1}
    with Session(engine) as db:
        assert set(db.scalars(select(AttributionCard.healing_task_id))) == {"suspected", "other"}


def test_preexisting_graded_clean_card_keeps_its_decision_when_cost_context_is_introduced(
    board, engine, agent
):
    def digest(payload):
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()

    with Session(engine) as db, db.begin():
        task(
            db, "archived", tags=["SINGLE_ROUND_CLEAN_PASS"], final="success", first_outer="success"
        )
    board.run_week(WEEK)
    # Reconstruct the persisted digest format of a card graded before cost cohorts existed.
    context = json.loads(agent.attributions[0])["task"]
    for name in ("clean_pass_role", "duration_sec", "total_tokens"):
        context.pop(name, None)
    detail = {"healing_task_id", "rounds", "all_categories", "human_diff"}
    with Session(engine) as db, db.begin():
        c = card(db, "archived")
        anchor = {
            "kind": "task",
            "healing_task_id": "archived",
            "analysis_digest": digest(context),
            "context_digest": digest({k: v for k, v in context.items() if k not in detail}),
        }
        c.evidence_refs = [anchor, *c.evidence_refs[1:]]
        c.confidence, c.human_audit_accurate, c.human_audit_note = "low", False, "已核对历史结论"
        c.root_cause = "人工保留的历史措辞"
    agent.attributions.clear()
    board.run_week(WEEK)
    board.run_week("2026-W49")
    assert agent.attributions == []
    with Session(engine) as db:
        c = card(db, "archived")
        assert (c.root_cause, c.human_audit_accurate, c.human_audit_note) == (
            "人工保留的历史措辞",
            False,
            "已核对历史结论",
        )
        assert c.evidence_refs[0]["clean_pass_role"] == "control" and c.pattern_id is None


def test_regraded_template_with_same_id_must_still_match_original_core(
    board, engine, http, agent, storage
):
    def grade(key, accurate):
        with Session(engine) as db:
            card_id = card(db, key).card_id
        assert http.post(
            f"{API}/audit-sample/{card_id}",
            headers=REVIEW,
            json={"human_audit_accurate": accurate, "human_audit_note": "已复核"},
        ).is_success
        return card_id

    with Session(engine) as db, db.begin():
        task(db, "source", days=-28)
    board.run_week("2026-W44")
    source_id = grade("source", True)
    with Session(engine) as db, db.begin():
        for key in ("ungraded", "graded"):
            task(db, key)
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        assert card(db, "ungraded").reused_from_card_id == source_id
        assert card(db, "graded").reused_from_card_id == source_id
        uri = storage.put_bytes("mr/correction.diff", b"-old diagnosis\n+different fix")
        db.add(
            MrBackfillEvent(
                healing_task_id="source",
                repo_id="r",
                mr_iid="1",
                mr_ref="r!1",
                human_net_diff_uri=uri,
            )
        )
    grade("graded", True)
    board.run_week("2026-W44")
    assert grade("source", True) == source_id
    agent.attributions.clear()
    board.run_week(WEEK)
    assert [json.loads(p)["task"]["healing_task_id"] for p in agent.attributions] == ["ungraded"]
    with Session(engine) as db:
        assert card(db, "ungraded").reused_from_card_id is None
        assert card(db, "graded").human_audit_accurate is True


def test_late_diff_on_ungraded_source_outside_window_waits_for_its_own_replay(
    board, engine, agent, storage, monkeypatch
):
    with Session(engine) as db, db.begin():
        task(db, "archived-mr", days=-28)
        task(db, "new-window", fp="different")
    board.run_week("2026-W44")
    with Session(engine) as db, db.begin():
        old_refs = card(db, "archived-mr").evidence_refs
        uri = storage.put_bytes("mr/outside-window.diff", b"+late correction")
        db.add(
            MrBackfillEvent(
                healing_task_id="archived-mr",
                repo_id="r",
                mr_iid="2",
                mr_ref="r!2",
                human_net_diff_uri=uri,
            )
        )
    reads = []
    read = storage.get_bytes

    def track(uri):
        reads.append(uri)
        return read(uri)

    monkeypatch.setattr(storage, "get_bytes", track)
    agent.attributions.clear()
    board.run_week(WEEK)
    assert uri not in reads
    assert [json.loads(p)["task"]["healing_task_id"] for p in agent.attributions] == ["new-window"]
    with Session(engine) as db:
        assert card(db, "archived-mr").evidence_refs == old_refs
    board.run_week("2026-W44")
    assert uri in reads
