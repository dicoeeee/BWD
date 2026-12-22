from unittest.mock import Mock

import pytest
from rework11_fixtures import reviewer, s8_repos
from s8_fixtures import GENERIC, NOTE, checked, manual
from sqlalchemy.orm import Session
from workbench_fixtures import API, WEEK, card, pattern, task

from bwd.apps.worker import main as worker
from bwd.kernel.models import HealingTask

__all__ = ["reviewer", "s8_repos"]


@pytest.fixture
def mixed_family(board, engine):
    with Session(engine) as db, db.begin():
        task(db, "mine")
        task(db, "hidden", product="private", release="hidden-release")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        pattern(db, "private-survivor")
        db.flush()
        pattern(db, "alias").merged_into_pattern_id = "private-survivor"
        db.flush()
        card(db, "hidden").pattern_id = "private-survivor"
        mine = card(db, "mine")
        mine.pattern_id = "alias"
        return mine.card_id


def test_weekly_hides_mixed_survivor_without_dropping_visible_tasks(mixed_family, http):
    report = checked(http.get(API + "/overview/weekly", params={"release_id": "R1"}))
    assert report["task_count"] == report["kpis"]["outer_success"]["denominator"] == 1
    assert report["top_patterns"] == []


def test_proposal_rationale_is_independent_from_title_and_keeps_original_evidence_scope(
    board, engine, reviewer, s8_repos, http
):
    with Session(engine) as db, db.begin():
        task(db, "reason-alpha")
        task(db, "reason-beta", product="beta", project="web")
    board.run_week(WEEK)
    with Session(engine) as db:
        ids = [card(db, key).card_id for key in ("reason-alpha", "reason-beta")]
    reason = "两个项目分别记录了相同的构建失败。"
    p = checked(manual(reviewer, s8_repos, evidence_card_ids=ids, change_rationale=reason))
    assert p["title"] != reason and p["change_rationale"] == reason

    def visible_reason():
        rows = checked(http.get(API + "/proposals"))
        return next(
            row["change_rationale"] for row in rows if row["proposal_id"] == p["proposal_id"]
        )

    assert visible_reason() is None
    with Session(engine) as db, db.begin():
        moved = db.get_one(HealingTask, "reason-beta")
        moved.product_id, moved.project_id = "alpha", "core"
    assert visible_reason() is None
    legacy = checked(manual(reviewer, s8_repos))
    assert legacy["change_rationale"] is None


@pytest.mark.parametrize("explicit", [False, True], ids=["inferred", "supplied"])
def test_manual_s7_rejects_partial_family(mixed_family, reviewer, s8_repos, explicit):
    evidence = {"evidence_card_ids": [mixed_family]} if explicit else {}
    result = manual(
        reviewer, s8_repos, NOTE, repo=GENERIC, pattern_id="private-survivor", **evidence
    )
    assert result.status_code == 404
    assert checked(reviewer.get(API + "/proposals")) == []


def test_worker_finishes_later_skills_then_reports_all_failures(monkeypatch):
    board, queue = Mock(), Mock()
    board.active_skills.return_value = ["analysis-fails", "proposal-fails", "healthy"]
    board.run_week.side_effect = [ValueError("analysis error"), None, None]
    queue.generate.side_effect = [ValueError("proposal error"), None]
    monkeypatch.setattr(worker, "create_db_engine", Mock())
    monkeypatch.setattr(worker, "build_workbench", Mock(return_value=board))
    monkeypatch.setattr(worker, "build_proposals", Mock(return_value=queue))
    with pytest.raises(RuntimeError) as failure:
        worker.run_weekly_pipeline.run(WEEK)
    assert "analysis-fails" in str(failure.value) and "proposal-fails" in str(failure.value)
    assert [c.args for c in board.run_week.call_args_list] == [
        (WEEK, key) for key in board.active_skills.return_value
    ]
    assert [c.kwargs["skill_id"] for c in queue.generate.call_args_list] == [
        "proposal-fails",
        "healthy",
    ]
