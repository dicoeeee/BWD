import json

import pytest
from fastapi.testclient import TestClient
from s8_fixtures import (
    CAT,
    ENTERPRISE,
    GENERIC,
    GUIDE,
    PROFILE,
    SKILL,
    WB,
    checked,
    manual,
    patch,
    profile_change,
    review,
    s8_repos,
    verify,
)
from sqlalchemy.orm import Session

from bwd.adapters.git import git
from bwd.apps.api.main import create_app
from bwd.kernel.digests import compute_tree_digest
from bwd.kernel.models import ImprovementProposal, S8CheckReceipt, Skill

__all__ = ["s8_repos"]


@pytest.fixture
def client(s8_repos, demo_targets):
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as http:
        yield http


def test_manual_drift_clauses_and_duplicate_ids(client, s8_repos, engine):
    p = checked(
        manual(client, s8_repos, SKILL, repo=GENERIC, change=lambda s: s.replace("确认", "核对"))
    )
    assert p["pattern_id"] is None and p["status"] == "NEEDS_SPEC_REVIEW"
    items = p["spec_review_items"]
    assert items[0]["source"] == SKILL and items[0]["case_ids"]
    assert review(client, p).status_code == 409
    approved = checked(review(client, p, confirmed_clause_ids=[i["behavior_id"] for i in items]))
    assert approved["status"] == "approved" and approved["s8a_receipt_id"] != p["s8a_receipt_id"]
    (item,) = approved["spec_review_items"]
    assert item["confirmed_by"] == "reviewer" and item["updated_sha256"] != item["baseline_sha256"]
    checked(verify(client, approved))
    tree = s8_repos.root / GENERIC
    original_cat = (tree / CAT).read_text()
    old_guide = (s8_repos.root / ENTERPRISE / GUIDE).read_text()
    alt_guide_diff = patch(GUIDE, old_guide, old_guide + "补充核对步骤。\n")
    for label, change in (
        ("dup-id", lambda s: json.dumps(json.loads(s) * 2) + "\n"),
        ("bad-json", lambda s: "[?\n"),
    ):
        (tree / CAT).write_text(change(original_cat))
        git(tree, "commit", "-qam", "Corrupt trusted catalog: " + label)
        ref = "refs/heads/bad-catalog-" + label
        git(tree, "push", str(s8_repos.root / (GENERIC + ".git")), "HEAD:" + ref)
        with Session(engine) as db, db.begin():
            db.get_one(Skill, "ci-self-healing").verified_eval_ref = ref
        blocked = checked(manual(client, s8_repos))
        assert blocked["status"] == "s8a_blocked" and not blocked["spec_review_items"]
        assert review(client, blocked).status_code == 409
        assert review(client, blocked, git_diff_text=alt_guide_diff).status_code == 409
        with Session(engine) as db:
            r = db.get_one(S8CheckReceipt, blocked["s8a_receipt_id"])
            assert not r.drift_detected and r.catalog_exit_code > 0
            assert (r.blocking_error or "").startswith("catalog:")
    (tree / CAT).write_text(original_cat)
    git(tree, "commit", "-qam", "Restore fixture catalog")


def test_review_optimistic_edit_merge_and_immutable_tag(client, s8_repos, engine):
    p = checked(manual(client, s8_repos))
    assert p["status"] == "pending_review"
    old = (s8_repos.root / ENTERPRISE / GUIDE).read_text()
    edit = checked(review(client, p, "edit", git_diff_text=patch(GUIDE, old, old + "新记录\n")))
    assert edit["s8a_receipt_id"] != p["s8a_receipt_id"] and edit["status"] == "pending_review"
    for key in ("diff_sha256", "s8a_receipt_id"):
        assert review(client, edit, **{"expected_" + key: p[key]}).status_code == 409
    approved = checked(review(client, edit))
    q = checked(manual(client, s8_repos))
    checked(review(client, q))
    assert verify(client, approved, q).status_code == 409
    receipt = checked(verify(client, approved))
    assert receipt["proposal_ids"] == [p["proposal_id"]] and receipt["candidate_tag"]
    assert receipt in checked(client.get(WB + "/s8b/receipts"))
    tree = s8_repos.host.checkout_clean_worktree(GENERIC, receipt["candidate_tag"])
    for path, key, packaged in [
        (tree / SKILL.rsplit("/", 1)[0], "generic_skill_sha256", False),
        (tree / "bundle", "enterprise_bundle_sha256", True),
    ]:
        (path / ".DS_Store").write_bytes(b"desktop")
        assert compute_tree_digest(path, packaged=packaged) == receipt[key]
    with Session(engine) as db, db.begin():
        r = db.get_one(S8CheckReceipt, receipt["receipt_id"])
        assert set(r.check_summary_json) >= {"catalog", "check", "isolation", "regression"}
        db.get_one(ImprovementProposal, q["proposal_id"]).git_diff_text += "tampered\n"
    assert verify(client, q).status_code == 409


def test_cached_generic_skips_and_enterprise_risk(client, s8_repos, engine):
    def receipt(p):
        with Session(engine) as db:
            return db.get_one(S8CheckReceipt, p["s8a_receipt_id"])

    first = receipt(checked(manual(client, s8_repos)))
    p = checked(manual(client, s8_repos))
    assert not first.cache_reused and receipt(p).cache_reused
    baseline = first.verified_baseline_json
    assert set(baseline) >= {
        "verified_skill_commit",
        "verified_eval_commit",
        "sealed_evidence_ref",
        "sealed_evidence_sha256",
        "runtime_config",
        "allowed_skips",
    }
    with Session(engine) as db, db.begin():
        db.get_one(Skill, "ci-self-healing").allowed_skips = ["optional-check"]
    with TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as other:
        miss = receipt(checked(manual(other, s8_repos)))
        assert not miss.cache_reused and "regression" in miss.check_summary_json
    for path, change, risk in [
        (PROFILE, lambda s: s.replace("构建", "编译"), "medium"),
        (PROFILE, profile_change, "high"),
        ("enterprise-policy.json", lambda s: '{"ban_rules":[]}\n', "high"),
        ("enterprise_output_spec.json", lambda s: s + "\n", "high"),
    ]:
        obj = checked(manual(client, s8_repos, path, change=change))
        assert obj["risk_level"] == risk and obj["status"] == "pending_review"
        assert obj["modifies_profile_disposition"] == (change is profile_change)


def test_kb_admission_snapshot_and_repo_project_permissions(client, s8_repos, monkeypatch):
    path = (
        s8_repos.file("bwd-kb-beta", "KNW-0001")
        .relative_to(s8_repos.root / "bwd-kb-beta")
        .as_posix()
    )
    p = checked(manual(client, s8_repos, path, repo="bwd-kb-beta"))
    assert p["risk_level"] == "low"
    checked(review(client, p))
    r = checked(verify(client, p))
    assert r["candidate_snapshot_id"] and r["proposal_ids"] == [p["proposal_id"]]
    for user in ("alpha", "beta"):
        with TestClient(create_app(), headers={"x-bwd-user": user}) as scoped:
            assert manual(scoped, s8_repos).status_code == 403
            assert review(scoped, p).status_code == 403
            assert (
                p["proposal_id"]
                in {v["proposal_id"] for v in checked(scoped.get(WB + "/proposals"))}
            ) == (user == "beta")
            configs = checked(scoped.get(WB + "/configs"))
            assert any("projects/beta/web" in v["path"] for v in configs) == (user == "beta")
    from bwd.apps import bootstrap
    from bwd.kernel.auth import TrustedCallerIdentity

    class LimitedAuth:
        def resolve_caller(self, _):
            return TrustedCallerIdentity(
                user_id="alpha-reviewer",
                is_bwd_reviewer=True,
                allowed_products={"alpha"},
                allowed_projects={"core"},
            )

    monkeypatch.setattr(bootstrap, "build_auth", lambda _: LimitedAuth())
    with TestClient(create_app()) as limited:
        assert manual(limited, s8_repos, path, repo="bwd-kb-beta").status_code == 404
        assert review(limited, p).status_code == 404
        own_private = s8_repos.file("bwd-kb-alpha", "KNW-0004")
        rel = own_private.relative_to(s8_repos.root / "bwd-kb-alpha").as_posix()
        assert manual(limited, s8_repos, rel, repo="bwd-kb-alpha").status_code == 404
        assert manual(limited, s8_repos, "projects/beta/web/case-source.md").status_code == 404
