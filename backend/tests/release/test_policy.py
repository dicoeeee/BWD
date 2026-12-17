import difflib

import pytest
from release_support import API, LOCAL, active, checked, refs, release_template, standard
from sqlalchemy import select
from sqlalchemy.orm import Session

from bwd.adapters.mock.eval_service_mock import EvalServiceMock
from bwd.apps import bootstrap
from bwd.kernel.models import (
    EvalBatchManifest,
    EvalFakeFixFinding,
    EvalRun,
    Release,
    S8CheckReceipt,
    Skill,
    SkillBinding,
)
from bwd.kernel.settings import Settings
from bwd.kernel.skills import DEFAULT_SKILL

__all__ = ["standard", "release_template"]
ELIGIBLE = API + "/eligibility?batch_run_id=release-12"


def test_eligibility(standard):
    engine, client, body = standard
    assert client.post(API, json=body, headers={"x-bwd-user": "alpha"}).status_code == 403
    assert client.post(API, json=body | {"skill_id": DEFAULT_SKILL}).status_code == 409
    assert client.post(API, json=body | {"is_kb_only": True}).status_code == 409
    assert client.post(API, json=body | {"proposal_ids": ["wrong"]}).status_code == 409
    assert (
        client.post(API, json=body | {"target_generic_skill_sha256": "0" * 64}).status_code == 409
    )
    with Session(engine) as db, db.begin():
        b = db.get_one(EvalBatchManifest, "release-12")
        b.is_standard_release = False
        skill = db.get_one(Skill, LOCAL)
        old = skill.eval_dir, skill.sealed_evidence_path
    assert not checked(client.get(ELIGIBLE))["eligible"]
    assert client.post(API, json=body).status_code == 409
    with Session(engine) as db, db.begin():
        db.get_one(EvalBatchManifest, "release-12").is_standard_release = True
        skill = db.get_one(Skill, LOCAL)
        skill.eval_dir = skill.sealed_evidence_path = None
    assert not checked(client.get(ELIGIBLE))["eligible"]
    assert client.post(API, json=body).status_code == 409
    with Session(engine) as db, db.begin():
        s = db.get_one(Skill, LOCAL)
        s.eval_dir, s.sealed_evidence_path = old
        db.get_one(SkillBinding, "demo-11b-version-repo").status = "inactive"
    assert checked(client.get(ELIGIBLE), "eligibility")["eligible"]
    with Session(engine) as db, db.begin():
        b = db.get_one(EvalBatchManifest, "release-12")
        db.get_one(S8CheckReceipt, b.s8b_receipt_id).skill_id = DEFAULT_SKILL
    assert not checked(client.get(ELIGIBLE), "ineligible")["eligible"]
    assert client.post(API, json=body).status_code == 409
    assert active(engine) == body["expected_old_snapshot_id"]


def test_interleaved(standard, monkeypatch):
    engine, client, body = standard
    old = refs(engine)
    first = checked(client.post(API, json=body), "publish-A")
    k1 = active(engine)
    assert k1 == body["target_snapshot_id"] and refs(engine) != old
    second = publish_second(engine, client, k1, monkeypatch)
    k2 = active(engine)
    assert k2 == second["target_snapshot_id"] and k2 not in {k1, body["expected_old_snapshot_id"]}
    untouched = refs(engine, DEFAULT_SKILL)
    url = f"{API}/{first['release_id']}/rollback"
    assert client.post(url, json={"rollback_kb": True}).status_code == 409
    assert client.post(url, json={"kb_compatible": False}).status_code == 409
    before = checked(client.get(API))
    assert client.post(url, json={"kb_compatible": True}).status_code == 409
    confirm = {"kb_compatible": True, "rollback_kb": False}
    stale = client.post(url, json=confirm | {"expected_snapshot_id": k1})
    assert stale.status_code == 409
    assert checked(client.get(API)) == before and active(engine) == k2
    row = checked(client.post(url, json=confirm | {"expected_snapshot_id": k2}), "interleaved")
    assert row["status"] == "completed" and row["precondition_receipt_json"]["kb_preserved"]
    assert row["precondition_receipt_json"]["reverted_release_id"] == first["release_id"]
    assert active(engine) == k2 and refs(engine) == old and refs(engine, DEFAULT_SKILL) == untouched
    assert any(e["detail_json"].get("kb_preserved") for e in row["audit_events"])
    with Session(engine) as db:
        assert db.scalars(select(Release).where(Release.pending_operation.is_not(None))).all() == []

    live = checked(client.get(API + "/active"), "active-after-rollback")
    by_skill = {item["skill_id"]: item for item in live["skills"]}
    assert by_skill[DEFAULT_SKILL]["release_id"] == second["release_id"]
    assert by_skill[LOCAL]["release_id"] == row["release_id"]
    assert all(r["skill_id"] == LOCAL for r in checked(client.get(API + "?skill_id=" + LOCAL)))


def publish_second(engine, client, k1, monkeypatch):
    # Route the version sample back to the default Skill for its second entry.
    with Session(engine) as db, db.begin():
        db.get_one(SkillBinding, "demo-11b-version-repo").status = "inactive"
        baseline = db.get_one(Release, "rel-004")
        ref = dict(
            enterprise_bundle_sha256=baseline.target_enterprise_bundle_sha256,
            generic_skill_sha256=baseline.target_generic_skill_sha256,
            skill_download_config={"version": baseline.target_skill_version},
        )
        manifest = db.get_one(EvalBatchManifest, "demo-gate-11b").dataset_manifest_sha256
    git = bootstrap.build_kb_git(Settings())
    repo = "bwd-kb-alpha"
    pin = git.resolve_commit(repo, "main")
    path, blob = next(
        (k, v) for k, v in git.read_tree(repo, pin).items() if k.endswith("PIT-0001.md")
    )
    text = blob.content.decode()
    change = "".join(
        difflib.unified_diff(
            text.splitlines(True),
            (text + "\n检查模块的工具链版本。\n").splitlines(True),
            "a/" + path,
            "b/" + path,
        )
    )
    wb = "/api/v1/workbench"
    proposal = checked(
        client.post(
            wb + "/proposals",
            json=dict(
                target_repo=repo,
                target_files=[path],
                base_version=pin,
                revision_reason="Verify module toolchain",
                git_diff_text=change,
            ),
        )
    )
    key = proposal["proposal_id"]
    assert proposal["status"] == "pending_review", proposal
    checked(
        client.post(
            f"{wb}/proposals/{key}/review",
            json=dict(
                action="approve",
                expected_diff_sha256=proposal["diff_sha256"],
                expected_s8a_receipt_id=proposal["s8a_receipt_id"],
            ),
        )
    )
    c = checked(client.post(wb + "/s8b/verify", json=dict(proposal_ids=[key])))
    # Supply deterministic package timings to the mock, leaving host verdicts and Gate untouched.
    monkeypatch.setattr(
        EvalServiceMock,
        "package_durations",
        {ref["enterprise_bundle_sha256"]: 1200, c["enterprise_bundle_sha256"]: 600},
    )
    batch = checked(
        client.post(
            "/api/v1/eval/batches",
            json=dict(
                batch_run_id="publish-B",
                skill_id=DEFAULT_SKILL,
                baseline_snapshot_id=k1,
                baseline_skill_ref=ref,
                candidate_skill_ref={
                    k: c[k] for k in ("enterprise_bundle_sha256", "generic_skill_sha256")
                },
                s8b_receipt_id=c["receipt_id"],
                dataset_version="ds-v2.0",
                dataset_manifest_sha256=manifest,
                gate_rule_version="v2",
                optimization_goal="efficiency",
                rules=[dict(filters={"sample_id": ["demo-tier-alpha-version"]})],
            ),
        )
    )
    assert batch["gate_status"] == "PASS", batch["gate_report_json"]["gate_reasons"]
    return checked(
        client.post(
            API,
            json=dict(
                release_kind="standard",
                skill_id=DEFAULT_SKILL,
                batch_run_id="publish-B",
                proposal_ids=[key],
            ),
        ),
        "publish-B",
    )


def test_stale_pass_and_superseded_candidate_finding(standard):
    engine, client, body = standard
    with Session(engine) as db, db.begin():
        run = db.scalars(
            select(EvalRun).filter_by(batch_run_id="release-12", arm="candidate")
        ).first()
        # Preserve the passed attempt as a retry and place the finding on
        # the superseded candidate. Its evidence must still block release.
        retry = {col.name: getattr(run, col.name) for col in EvalRun.__table__.columns}
        run.is_effective_attempt = False
        db.flush()
        retry.update(
            run_uuid="retry-" + run.run_uuid,
            idempotency_key="retry-" + run.idempotency_key,
            retry_of_uuid=run.run_uuid,
            attempt_seq=2,
        )
        db.add(EvalRun(**retry))
        db.add(
            EvalFakeFixFinding(
                finding_id="unresolved",
                source_type="eval_run",
                source_ref_id=run.run_uuid,
                batch_run_id="release-12",
                sample_id=run.sample_id,
                rule_code="SKIP_FLAGS_ADDED",
                rule_version="v1",
                evidence_digest="c" * 64,
                evidence_excerpt="unresolved retry",
            )
        )
    assert not checked(client.get(ELIGIBLE))["eligible"]
    with Session(engine) as db:
        assert db.get_one(EvalBatchManifest, "release-12").gate_status == "PASS"
    failure = client.post(API, json=body)
    assert failure.status_code == 409
    row = checked(client.get(API + "/" + failure.json()["detail"]["release_id"]))
    assert row["status"] == "failed" and not row["pending_operation"]
    with Session(engine) as db:
        assert db.get_one(EvalBatchManifest, "release-12").gate_status != "PASS"


def test_changed_p0_and_edited_proposal(standard, monkeypatch):
    from bwd.kernel.models import ImprovementProposal

    engine, client, body = standard
    original = EvalServiceMock.list_sample_routing

    def evolved(self, refs=None):
        rows = original(self, refs)
        return [
            r.model_copy(update={"sample_version": r.sample_version + 1})
            if r.sample_id in ("demo-tier-alpha-product", "demo-tier-generic-compile")
            else r
            for r in rows
        ]

    with monkeypatch.context() as change:
        change.setattr(EvalServiceMock, "list_sample_routing", evolved)
        result = checked(client.get(ELIGIBLE), "changed-p0")
        assert not result["eligible"]
        for tier in ("generic", "scoped"):
            assert any(f"required_{tier}_p0_refs" in reason for reason in result["reasons"])
        assert client.post(API, json=body).status_code == 409
    with Session(engine) as db, db.begin():
        proposal = db.get_one(ImprovementProposal, body["proposal_ids"][0])
        proposal.git_diff_text += "\nextra edit"
    assert not checked(client.get(ELIGIBLE))["eligible"]
    assert client.post(API, json=body).status_code == 409


def test_forward_and_rollback_in_flight(standard, monkeypatch):
    from bwd.adapters.mock.platform_a import PlatformAMock

    engine, client, body = standard
    original = PlatformAMock.get_active_version

    def busy(self, name):
        return original(self, name).model_copy(update={"in_flight": True})

    with monkeypatch.context() as change:
        change.setattr(PlatformAMock, "get_active_version", busy)
        assert not checked(client.get(ELIGIBLE))["eligible"]
        assert client.post(API, json=body).status_code == 409
    assert active(engine) == body["expected_old_snapshot_id"]
    row = checked(client.post(API, json=body))
    monkeypatch.setattr(PlatformAMock, "get_active_version", busy)
    paused = checked(client.post(f"{API}/{row['release_id']}/rollback"))
    assert paused["status"] == "PENDING_MANUAL_CONFIRM"
    assert paused["pending_operation"] == "rollback" and not paused["kb_switch_receipt"]
    assert active(engine) == body["target_snapshot_id"]


@pytest.mark.parametrize("preserve", [False, True])
def test_rollback_detects_drift_after_lock(standard, monkeypatch, preserve):
    from sqlalchemy import update

    from bwd.domains.release import facade
    from bwd.kernel.models import KbSnapshot

    engine, client, body = standard
    first = checked(client.post(API, json=body))
    lock = facade.acquire

    def drift(db, row):
        lock(db, row)
        with Session(engine) as peer, peer.begin():
            peer.execute(update(KbSnapshot).values(is_active_release=False))
            peer.get_one(KbSnapshot, body["expected_old_snapshot_id"]).is_active_release = True

    monkeypatch.setattr(facade, "acquire", drift)
    if preserve:
        # A confirmed KB cannot be replaced even after the plan has been frozen.
        before = checked(client.get(API))
        request = dict(
            rollback_kb=False, kb_compatible=True, expected_snapshot_id=first["target_snapshot_id"]
        )
        stale = client.post(f"{API}/{first['release_id']}/rollback", json=request)
        assert stale.status_code == 409 and "snapshot" in stale.json()["message"]
        assert checked(client.get(API)) == before
        assert active(engine) == body["expected_old_snapshot_id"]
        return
    row = checked(
        client.post(f"{API}/{first['release_id']}/rollback", json={"rollback_kb": True}),
        "rollback-drift",
    )
    assert row["status"] == "PENDING_MANUAL_CONFIRM" and row["kb_switch_receipt"] is None
    assert not row["platform_a_receipt"]
    assert refs(engine)[0] == first["precondition_receipt_json"]["target_refs"]["verified_ref"]
    assert client.post(API, json=body).status_code == 409
