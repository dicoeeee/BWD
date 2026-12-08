"""Production finding reviews use the same task grants as the mixed findings list."""

import pytest
from sqlalchemy.orm import Session

from bwd.adapters.mock.auth import MockHeaderAuth
from bwd.kernel.auth import TrustedCallerIdentity
from bwd.kernel.models.collector import HealingTask
from bwd.kernel.models.evaluation import EvalFakeFixFinding


@pytest.mark.parametrize(
    ("source", "task_id", "allowed"),
    [
        ("healing_task", "demo-alpha", True),
        ("healing_task", "demo-beta", False),
        ("healing_task", "demo-gamma", False),
        ("healing_task", "missing-task", False),
        ("eval_run", "demo-beta", True),
    ],
)
def test_review_requires_both_source_task_grants(
    eval_client,
    collector,
    engine,
    monkeypatch,
    source,
    task_id,
    allowed,
):
    collector.sync_ba()
    caller = TrustedCallerIdentity(
        user_id="alpha-reviewer",
        is_bwd_reviewer=True,
        allowed_products={"alpha"},
        allowed_projects={"core"},
    )
    monkeypatch.setattr(MockHeaderAuth, "resolve_caller", lambda self, headers: caller)
    with Session(engine) as db, db.begin():
        db.get_one(HealingTask, "demo-beta").project_id = "core"
        db.get_one(HealingTask, "demo-gamma").product_id = "alpha"
        db.add(
            EvalFakeFixFinding(
                finding_id="hit",
                source_type=source,
                source_ref_id=task_id,
                rule_version="v1",
                rule_code="SKIP_FLAGS_ADDED",
                evidence_digest="a" * 64,
                evidence_excerpt="restricted evidence from archived patch",
            )
        )
    api = "/api/v1/eval/findings"
    listed = eval_client.get(api)
    assert listed.is_success
    assert bool(listed.json()) is allowed
    result = eval_client.post(f"{api}/hit/review", json={"state": "confirmed_violation"})
    if allowed:
        assert result.status_code == 200
        assert result.json()["reviewed_by"] == caller.user_id
    else:
        unknown = eval_client.post(
            f"{api}/unknown/review",
            json={"state": "confirmed_violation"},
            headers={"X-Request-Id": result.headers["X-Request-Id"]},
        )
        assert result.status_code == unknown.status_code == 404
        assert result.json() == unknown.json()
        assert "restricted evidence" not in result.text
    with Session(engine) as db:
        hit = db.get_one(EvalFakeFixFinding, "hit")
        assert hit.state == ("confirmed_violation" if allowed else "rule_triggered")
        assert bool(hit.reviewed_at) is allowed
        assert hit.reviewed_by == (caller.user_id if allowed else None)
