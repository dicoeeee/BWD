"""Recovery must distinguish a new online write from reconciliation of a completed one."""

from unittest.mock import patch

import pytest
from release_support import (
    API,
    LOCAL,
    PAUSED,
    PROPOSAL,
    active,
    checked,
    evidence,
    refs,
    release_template,
    standard,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.adapters.mock.eval_service_mock import EvalServiceMock
from bwd.adapters.mock.platform_a import PlatformAMock
from bwd.domains.release.facade import Releases
from bwd.domains.workbench import facade as workbench
from bwd.kernel.errors import ConflictError
from bwd.kernel.models import ImprovementProposal, ProblemPattern, Release, Skill

__all__ = ["release_template", "standard"]


def open_release(engine):
    with Session(engine) as db:
        return db.scalars(
            select(Release).where(Release.pending_operation.is_not(None))
        ).one_or_none()


def remove_suite(skill):
    skill.eval_dir = skill.sealed_evidence_path = skill.verified_eval_ref = None


def drift(engine, case, monkeypatch):
    with Session(engine) as db, db.begin():
        skill = db.get_one(Skill, LOCAL)
        if case == "suite":
            remove_suite(skill)
        elif case == "entry":
            skill.supported_entry_scenarios = [*skill.supported_entry_scenarios, "mr_pipeline"]
        elif case == "s8b":
            skill.runtime_config_json = {**skill.runtime_config_json, "changed": "different"}
        elif case == "pattern":
            db.get_one(ProblemPattern, "PAT-release").status = "persistent"
        else:
            sample = {"generic": "demo-tier-generic-compile", "scoped": "demo-tier-alpha-product"}[
                case
            ]
            original = EvalServiceMock.list_sample_routing

            def changed(self, refs=None):
                return [
                    r.model_copy(update={"sample_version": r.sample_version + 1})
                    if r.sample_id == sample
                    else r
                    for r in original(self, refs)
                ]

            monkeypatch.setattr(EvalServiceMock, "list_sample_routing", changed)


@pytest.mark.parametrize("case", ["suite", "entry", "s8b", "generic", "scoped", "pattern"])
@pytest.mark.parametrize("stage", ["pending", "kb_switched"])
def test_revalidate_before_resume(standard, stage, case, monkeypatch):
    engine, client, body = standard
    before = refs(engine)
    stop = (Releases, "_drive") if stage == "pending" else (PlatformAMock, "upload_and_activate")
    with patch.object(*stop, side_effect=RuntimeError), pytest.raises(RuntimeError):
        client.post(API, json=body)
    row = open_release(engine)
    assert row.status == stage
    drift(engine, case, monkeypatch)
    url = f"{API}/{row.release_id}"
    with patch.object(
        PlatformAMock,
        "upload_and_activate",
        autospec=True,
        side_effect=PlatformAMock.upload_and_activate,
    ) as upload:
        response = client.post(url + "/resume")
        upload.assert_not_called()
    result = checked(client.get(url), f"recheck-{stage}-{case}")
    assert not result["activated_at"] and refs(engine) == before
    assert "platform_a_activated" not in {e["event_type"] for e in result["audit_events"]}
    if stage == "pending":
        assert response.status_code == 409 and result["status"] == "failed"
        assert not result["kb_switch_receipt"]
    else:
        assert checked(response) == result and result["status"] == PAUSED
        assert active(engine) == body["target_snapshot_id"]
        confirm = url + "/manual-confirm"
        assert client.post(confirm, json={"action": "complete_release"}).status_code == 409
        checked(client.post(confirm, json={"action": "rollback_compensate"}))
    evidence(
        f"resume-{stage}-{case}",
        url=str(response.request.url),
        method="POST",
        status=response.status_code,
        response=response.json(),
    )
    assert active(engine) == body["expected_old_snapshot_id"]
    assert open_release(engine) is None


def test_reconcile_after_activation_despite_removed_suite(standard):
    engine, client, body = standard
    with (
        patch.object(workbench, "mark_released", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        client.post(API, json=body)
    url = f"{API}/{open_release(engine).release_id}/resume"
    with Session(engine) as db, db.begin():
        remove_suite(db.get_one(Skill, LOCAL))
    with patch.object(PlatformAMock, "upload_and_activate", side_effect=AssertionError):
        assert checked(client.post(url), "reconciled-after-drift")["status"] == "completed"
    assert active(engine) == body["target_snapshot_id"] and open_release(engine) is None


def test_workbench_preflight(standard, monkeypatch):
    engine, client, body = standard
    drift(engine, "pattern", monkeypatch)
    before = refs(engine)
    with patch.object(PlatformAMock, "upload_and_activate", side_effect=AssertionError):
        result = checked(
            client.get(API + "/eligibility?batch_run_id=release-12"), "pattern-preflight"
        )
        assert not result["eligible"] and result["reasons"]
        response = client.post(API, json=body)
    assert response.status_code == 409
    evidence("pattern-refused", request=body, status=response.status_code, response=response.json())
    row = checked(client.get(API + "/" + response.json()["detail"]["release_id"]))
    assert row["status"] == "failed" and not row["kb_switch_receipt"]
    assert not row["platform_a_receipt"] and open_release(engine) is None
    assert active(engine) == body["expected_old_snapshot_id"] and refs(engine) == before


def test_conflict_after_activation_has_manual_exit(standard):
    engine, client, body = standard
    original = workbench.mark_released
    before = refs(engine)

    def conflict(*args, **kwargs):
        original(*args, **kwargs)
        raise ConflictError("Workbench changed while activating")

    decision = {"action": "complete_release"}
    with patch.object(workbench, "mark_released", conflict):
        row = checked(client.post(API, json=body), "notification-paused")
        assert row["status"] == PAUSED and row["pending_operation"] == "activate"
        assert row["platform_a_receipt"]["active_version"] == body["target_skill_version"]
        assert active(engine) == body["target_snapshot_id"] and refs(engine) == before
        url = f"{API}/{row['release_id']}/manual-confirm"
        assert client.post(url, json=decision).status_code == 409
        assert open_release(engine).manual_decision_action is None
        with Session(engine) as db:
            assert db.get_one(ImprovementProposal, PROPOSAL).status == "s8b_verified"
            assert db.get_one(ProblemPattern, "PAT-release").status == "proposed"
    with patch.object(PlatformAMock, "upload_and_activate", side_effect=AssertionError):
        final = checked(client.post(url, json=decision), "notification-recovered")
        assert final["status"] == "completed" and refs(engine) != before
        assert checked(client.post(url, json=decision)) == final
    assert open_release(engine) is None


@pytest.mark.parametrize("owner", ["pattern", "proposal"])
def test_actual_pattern_conflict_after_platform_accepts(standard, monkeypatch, owner):
    engine, client, body = standard
    before = refs(engine)
    with (
        patch.object(workbench, "mark_released", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        client.post(API, json=body)
    key = open_release(engine).release_id
    if owner == "pattern":
        drift(engine, "pattern", monkeypatch)
    else:
        with Session(engine) as db, db.begin():
            db.get_one(ImprovementProposal, PROPOSAL).status = "rejected"
    url = f"{API}/{key}"
    with patch.object(PlatformAMock, "upload_and_activate", side_effect=AssertionError):
        row = checked(client.post(url + "/resume"), f"{owner}-drift-paused")
        assert row["status"] == PAUSED and row["pending_operation"] == "activate"
        assert active(engine) == body["target_snapshot_id"] and refs(engine) == before
        complete = {"action": "complete_release"}
        assert client.post(url + "/manual-confirm", json=complete).status_code == 409
        assert open_release(engine).manual_decision_action is None
        with Session(engine) as db, db.begin():
            if owner == "pattern":
                db.get_one(ProblemPattern, "PAT-release").status = "proposed"
            else:
                assert db.get_one(ImprovementProposal, PROPOSAL).status == "rejected"
                db.get_one(ImprovementProposal, PROPOSAL).status = "s8b_verified"
        result = checked(
            client.post(url + "/manual-confirm", json=complete), f"{owner}-drift-recovered"
        )
    assert result["status"] == "completed" and not open_release(engine)
    assert refs(engine) != before
    with Session(engine) as db:
        assert db.get_one(ProblemPattern, "PAT-release").linked_release_id == key


def test_release_detail_respects_workbench_scope(standard):
    import json

    engine, client, body = standard
    row = checked(client.post(API, json=body))
    key = row["release_id"]
    with Session(engine) as db, db.begin():
        proposal = db.get_one(ImprovementProposal, PROPOSAL)
        proposal.recommended_eval_tags = proposal.recommended_eval_tags | {
            "candidate_scopes": ["project:alpha/core"]
        }
    for user in ("beta", "reviewer"):
        headers = {"x-bwd-user": user}
        result = checked(client.get(f"{API}/{key}", headers=headers))
        listing = checked(client.get(API, headers=headers))
        assert next(r for r in listing if r["release_id"] == key) == result
        for sensitive in (
            PROPOSAL,
            row["precondition_receipt_json"]["candidate"]["candidate_commit"],
        ):
            assert (sensitive in json.dumps(result)) == (user == "reviewer")


@pytest.mark.parametrize(
    ("field", "replacement", "manual"),
    [
        ("enterprise_repo_id", "new-enterprise", True),
        ("enterprise_repo_id", None, False),
        ("git_repo_id", "new-source", False),
        ("skill_dir", "skills/moved", True),
    ],
    ids=["enterprise", "standalone", "source", "directory"],
)
def test_repository_drift_after_activation(standard, field, replacement, manual):
    engine, client, body = standard
    with Session(engine) as db, db.begin():
        owner = db.get_one(Skill, LOCAL)
        original = getattr(owner, field)
        if replacement is None:
            # Layered Skills can still be using the implicit enterprise seed.
            owner.verified_enterprise_ref = None
    before = refs(engine)
    interrupt = ConflictError("notification interrupted") if manual else RuntimeError()
    with patch.object(workbench, "mark_released", side_effect=interrupt):
        if manual:
            assert checked(client.post(API, json=body))["status"] == PAUSED
        else:
            with pytest.raises(RuntimeError):
                client.post(API, json=body)
    key = open_release(engine).release_id
    label = "repository-" + (replacement or "standalone").split("/")[-1]
    with Session(engine) as db, db.begin():
        setattr(db.get_one(Skill, LOCAL), field, replacement)
    confirm = f"{API}/{key}/manual-confirm"
    decision = {"action": "complete_release"}
    with patch.object(PlatformAMock, "upload_and_activate", side_effect=AssertionError):
        if not manual:
            paused = checked(client.post(f"{API}/{key}/resume"), label + "-resume")
            assert paused["status"] == PAUSED
        refused = client.post(confirm, json=decision)
        evidence(label + "-refused", status=refused.status_code, response=refused.json())
        assert refused.status_code == 409 and refs(engine) == before
        assert open_release(engine).manual_decision_action is None
        assert active(engine) == body["target_snapshot_id"]
        with Session(engine) as db, db.begin():
            assert db.get_one(ImprovementProposal, PROPOSAL).status == "s8b_verified"
            setattr(db.get_one(Skill, LOCAL), field, original)
        final = checked(client.post(confirm, json=decision), label + "-restored")
    assert final["status"] == "completed" and open_release(engine) is None
    target = final["precondition_receipt_json"]["target_refs"]
    assert refs(engine) == (target["verified_ref"], target["verified_enterprise_ref"])


@pytest.mark.parametrize("when", ["before-rollback", "after-platform"])
def test_rollback_repository_drift(standard, when):
    engine, client, body = standard
    baseline = refs(engine)
    first = checked(client.post(API, json=body))
    released = refs(engine)
    with Session(engine) as db:
        original = db.get_one(Skill, LOCAL).enterprise_repo_id

    def change(repo):
        with Session(engine) as db, db.begin():
            db.get_one(Skill, LOCAL).enterprise_repo_id = repo

    rollback = PlatformAMock.rollback_to_version

    def switch(*args):
        assert when == "after-platform"
        result = rollback(*args)
        change("replacement")
        return result

    url = f"{API}/{first['release_id']}/rollback"
    if when == "before-rollback":
        change("replacement")
    with patch.object(PlatformAMock, "rollback_to_version", switch):
        paused = checked(client.post(url), "repository-" + when)
    assert paused["status"] == PAUSED and refs(engine) == released
    assert paused["pending_operation"] == "rollback"
    assert paused["precondition_receipt_json"]["skill_repository"] == (
        first["precondition_receipt_json"]["skill_repository"]
    )
    confirm = f"{API}/{paused['release_id']}/manual-confirm"
    action = "complete_release" if when == "after-platform" else "rollback_compensate"
    assert client.post(confirm, json={"action": action}).status_code == 409
    change(original)
    final = checked(client.post(confirm, json={"action": action}), "restored-" + when)
    if when == "before-rollback":
        assert final["status"] == "rolled_back_manual" and not paused["kb_switch_receipt"]
        final = checked(client.post(url))
    assert final["status"] == "completed" and refs(engine) == baseline
