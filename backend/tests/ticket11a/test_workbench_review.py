"""Registry write and S8 baseline regressions found in the Ticket 15 review."""

import pytest
from s8_fixtures import WB, checked, manual, review, verify
from skill_fixtures import DEFAULT, MR, SKILLS, bind_scope, definition, register
from sqlalchemy.orm import Session

from bwd.kernel.models import Skill


@pytest.mark.parametrize(
    "bad",
    [
        {"RETRIES": 3},
        {"FLAG": True},
        {"NESTED": {"MODE": "a"}},
        {"EMPTY": None},
        {"": "v"},
        {"KEY=": "v"},
        {"A\0B": "v"},
        {"A": "b\0c"},
    ],
)
def test_invalid_environment_rejected_before_storage(http, bad):
    path = f"{SKILLS}/{DEFAULT}"
    before = checked(http.get(path))
    invalid = {"runtime_config_json": bad}
    assert http.post(SKILLS, json=definition("bad-env") | invalid).status_code == 422
    assert http.get(SKILLS + "/bad-env").status_code == 404
    assert http.patch(path, json=invalid).status_code == 422
    assert checked(http.get(path)) == before


def test_legacy_environment_readable_repairable_and_s8_is_controlled(http, s8_repos, engine):
    with Session(engine) as db, db.begin():
        db.get_one(Skill, DEFAULT).runtime_config_json = {"RETRIES": 3}
    path = f"{SKILLS}/{DEFAULT}"
    assert checked(http.get(path))["runtime_config_json"] == {"RETRIES": 3}
    before = checked(http.get(WB + "/proposals"))
    reply = manual(http, s8_repos)
    assert reply.status_code == 409 and "runtime" in reply.json()["message"]
    assert checked(http.get(WB + "/proposals")) == before
    valid = {"RETRIES": "3", "OPTIONAL": "", "MODE": "a=b"}
    checked(http.patch(path, json={"runtime_config_json": valid}))
    assert checked(http.get(path))["runtime_config_json"] == valid
    assert checked(manual(http, s8_repos))["status"] == "pending_review"


def test_binding_compare_under_lock_retains_disable_and_scope(http):
    register(http, "repo-skill")
    coords = dict(product_id="alpha", project_id="core", repo_id="alpha-core")
    binding = bind_scope(http, "repo-skill", MR, "repo", **coords)
    path = SKILLS + "/repo-skill/bindings"
    endpoint = path + "/" + binding["binding_id"]
    old = binding["updated_at"]
    disabled = checked(http.patch(endpoint, json={"status": "inactive"}))
    assert old != disabled["updated_at"]
    change = dict(repo_id="alpha-core-2", expected_updated_at=old)
    for payload in (change, change | {"status": "active"}):
        stale = http.patch(endpoint, json=payload)
        assert stale.status_code == 409
        assert checked(http.get(path)) == [disabled]
    change["expected_updated_at"] = disabled["updated_at"]
    updated = checked(http.patch(endpoint, json=change))
    assert updated["status"] == "inactive" and updated["repo_id"] == change["repo_id"]
    for repo in (coords["repo_id"], change["repo_id"]):
        params = coords | dict(repo_id=repo, entry_scenario=MR)
        assert checked(http.get(SKILLS + "/resolve", params=params))["skill_id"] == DEFAULT


def test_approved_recheck_invalidates_old_receipt_and_needs_new_decision(http, s8_repos):
    p = checked(manual(http, s8_repos))
    approved = checked(review(http, p))
    checked(http.patch(SKILLS + "/" + DEFAULT, json={"runtime_config_json": {"MODE": "new"}}))
    assert verify(http, approved).status_code == 409
    new = checked(review(http, approved, "edit", git_diff_text=p["git_diff_text"]))
    assert new["s8a_receipt_id"] != p["s8a_receipt_id"]
    assert new["status"] == "pending_review" and new["diff_sha256"] == p["diff_sha256"]
    assert verify(http, new).status_code == 409
    assert review(http, approved, "reject").status_code == 409
    assert review(http, approved).status_code == 409
    assert checked(verify(http, checked(review(http, new))))["proposal_ids"] == [p["proposal_id"]]
