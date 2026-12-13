import pytest
from eval_fixtures import sample
from s8_fixtures import (
    ENTERPRISE,
    EVAL,
    GENERIC,
    NOTE,
    candidate,
    checked,
    coordinates,
    manual,
    review,
    verify,
)
from skill_fixtures import DEFAULT, SKILLS
from sqlalchemy import text

from bwd.adapters.git import git

URL = SKILLS + "/" + DEFAULT
POST = EVAL + "/batches"


def proposal(http, repos):
    p = checked(manual(http, repos, NOTE, repo=GENERIC))
    checked(review(http, p))
    return checked(verify(http, p))


def submission(http, receipt):
    checked(
        http.post(EVAL + "/samples", json=sample("member", status="active").model_dump(mode="json"))
    )
    ds = checked(http.post(EVAL + "/datasets/freeze", json={"dataset_version": "pins"}))
    ref = {k: receipt[k] for k in ("generic_skill_sha256", "enterprise_bundle_sha256")}
    return dict(
        batch_run_id="old",
        dataset_version="pins",
        dataset_manifest_sha256=ds["manifest_sha256"],
        baseline_skill_ref=ref | {"skill_download_config": coordinates(receipt)},
        candidate_skill_ref=ref,
        s8b_receipt_id=receipt["receipt_id"],
        gate_rule_version="v2",
        optimization_goal="efficiency",
    )


def runs(engine, key):
    with engine.connect() as db:
        return (
            db.execute(
                text(
                    "SELECT run_uuid FROM legacy_eval.eval_runs WHERE batch_run_id=:id "
                    "ORDER BY run_uuid"
                ),
                {"id": key},
            )
            .scalars()
            .all()
        )


@pytest.mark.parametrize(
    "field,repo", [("verified_ref", GENERIC), ("verified_enterprise_ref", ENTERPRISE)]
)
def test_effective_pins(http, s8_repos, engine, field, repo):
    receipt = proposal(http, s8_repos)
    body = submission(http, receipt)
    checked(http.post(POST, json=body))
    original = runs(engine, "old")
    assert len(original) == 2
    bare = s8_repos.root / (repo + ".git")
    alias = "refs/heads/alias"
    git(bare, "update-ref", alias, "refs/bwd/seed")
    checked(http.patch(URL, json={field: alias}))
    checked(http.post(POST, json=body | {"batch_run_id": "alias"}))
    assert len(runs(engine, "alias")) == 2
    tree = s8_repos.root / repo
    git(tree, "commit", "--allow-empty", "-qm", "new baseline")
    git(tree, "push", str(bare), "HEAD:refs/heads/changed")
    checked(http.patch(URL, json={field: "refs/heads/changed"}))
    checked(http.post(POST, json=body))
    assert runs(engine, "old") == original
    result = http.post(POST, json=body | {"batch_run_id": "drift"})
    with engine.connect() as db:
        count = db.scalar(
            text("SELECT count(*) FROM eval_batch_manifests WHERE batch_run_id='drift'")
        )
    assert (result.status_code, count, runs(engine, "drift")) == (409, 0, [])


def test_candidate_supplies_enterprise_commit(http, s8_repos):
    previous = candidate(http, s8_repos)
    checked(http.patch(URL, json={"verified_ref": previous["candidate_commit"]}))
    p = checked(
        manual(http, s8_repos, NOTE, repo=GENERIC, base_version=previous["candidate_commit"])
    )
    checked(review(http, p))
    body = submission(http, checked(verify(http, p)))
    tree = s8_repos.root / ENTERPRISE
    git(tree, "commit", "--allow-empty", "-qm", "unrelated fallback")
    git(tree, "push", str(s8_repos.root / (ENTERPRISE + ".git")), "HEAD:refs/heads/changed")
    checked(http.patch(URL, json={"verified_enterprise_ref": "refs/heads/changed"}))
    checked(http.post(POST, json=body))
