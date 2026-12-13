import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from chain_helpers import configure_two_skills, freeze_shared_dataset
from s8_fixtures import GENERIC, NOTE
from s8_fixtures import candidate as baseline_candidate
from skill_fixtures import DEFAULT, VERSION
from skill_http_helpers import (
    EVAL,
    MR,
    SKILLS,
    WB,
    add_sample,
    checked,
    coords,
    make_skill_repo,
    manual,
    review,
    standard_body,
    trial_count,
    verify,
)

from bwd.adapters.mock.eval_service_mock import EvalServiceMock
from bwd.domains.evaluation._internal import batches

URL = SKILLS + "/" + DEFAULT
POST = EVAL + "/batches"
REMOVE = dict(eval_dir=None, sealed_evidence_path=None, verified_eval_ref=None)


def proof(http, repos):
    p = checked(manual(http, repos, NOTE, repo=GENERIC))
    checked(
        review(http, p, confirmed_clause_ids=[i["behavior_id"] for i in p["spec_review_items"]])
    )
    return checked(verify(http, p))


def prepare(http, repos):
    r = proof(http, repos)
    add_sample(http, "row")
    checked(
        http.patch(
            EVAL + "/samples/row",
            json=dict(expected_route="policy_ban", expected_disposition="must_handoff_or_ban"),
        )
    )
    ds = checked(http.post(EVAL + "/datasets/freeze", json={"dataset_version": "ds"}))
    return standard_body(ds, r, "fresh")


def refused(http, engine, body):
    response = http.post(POST, json=body)
    assert (response.status_code, trial_count(engine, body["batch_run_id"])) == (409, 0), (
        response.text[:250]
    )


def test_unapproved(http, engine, s8_repos):
    body = prepare(http, s8_repos)
    body["policy_migrations"] = [
        dict(sample_id="row", baseline_sample_version=1, candidate_sample_version=2, confirmed=True)
    ]
    refused(http, engine, body)
    body["policy_migrations"][0]["confirmed"] = False
    refused(http, engine, body)


@pytest.mark.parametrize(
    "change",
    [
        dict(supported_entry_scenarios=[MR, "local_compile", "local_log_download", VERSION]),
        dict(runtime_config_json={"MODE": "changed"}),
        dict(allowed_skips=["extra"]),
        dict(sealed_evidence_path="evals/ci-self-healing"),
        dict(eval_dir="evals"),
    ],
)
def test_drift(http, engine, s8_repos, change):
    body = prepare(http, s8_repos)
    checked(http.post(POST, json=body))
    count = trial_count(engine, "fresh")
    checked(http.patch(URL, json=change))
    checked(http.post(POST, json=body))
    assert trial_count(engine, "fresh") == count > 0
    refused(http, engine, body | dict(batch_run_id="new"))


def archive(http):
    for row in checked(http.get(URL + "/bindings")):
        checked(http.patch(URL + "/bindings/" + row["binding_id"], json={"status": "inactive"}))
    checked(http.patch(URL, json={"status": "archived"}))


@pytest.mark.parametrize("change", [REMOVE, dict(applicable_languages=["go"]), "archive", "new-p0"])
def test_first_freeze_race(http, engine, s8_repos, monkeypatch, change):
    body = prepare(http, s8_repos)
    selected, resume = Event(), Event()
    original = batches.select_samples

    def pause(*args):
        result = original(*args)
        selected.set()
        assert resume.wait(15)
        return result

    monkeypatch.setattr(batches, "select_samples", pause)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(http.post, POST, json=body)
        try:
            assert selected.wait(15)
            if change == "archive":
                archive(http)
            elif change == "new-p0":
                add_sample(http, "additional", grade="p0_must_pass")
            else:
                checked(http.patch(URL, json=change))
        finally:
            resume.set()
        assert (future.result().status_code, trial_count(engine, "fresh")) == (409, 0)


def test_archive(http, s8_repos):
    pending = checked(manual(http, s8_repos))
    approved = checked(manual(http, s8_repos, NOTE, repo=GENERIC))
    checked(review(http, approved))
    archive(http)
    assert len(checked(http.get(WB + "/proposals"))) == 2
    assert (review(http, pending).status_code, verify(http, approved).status_code) == (409, 409)
    checked(review(http, pending, action="reject"))


def test_switch(client_factory, s8_repos, engine, monkeypatch):
    repo = "next_repo"
    make_skill_repo(
        s8_repos,
        repo,
        skill_dir="packages/local",
        eval_dir="offline/local",
        sealed_path="evidence/frozen",
        entry_script="packages/local/scripts/entry",
    )
    monkeypatch.setenv("BWD_SKILL_REPO_IDS", json.dumps([repo, GENERIC]))
    with client_factory() as http:
        body = prepare(http, s8_repos)
        checked(http.post(POST, json=body))
        count = trial_count(engine, "fresh")
        checked(
            http.patch(
                URL,
                json=dict(
                    git_repo_id=repo,
                    skill_dir="packages/local",
                    eval_dir="offline/local",
                    sealed_evidence_path="evidence/frozen",
                ),
            )
        )
        checked(manual(http, s8_repos, "packages/local/references/verification.md", repo=repo))
        assert {p["target_repo"] for p in checked(http.get(WB + "/proposals"))} == {repo, GENERIC}
        assert checked(http.get(WB + "/s8b/receipts"))[0]["candidate_repo"] == GENERIC
        checked(http.post(POST, json=body))
        assert trial_count(engine, "fresh") == count > 0
        refused(http, engine, body | dict(batch_run_id="new"))


def test_two_natural_passes(client_factory, s8_repos, monkeypatch, evidence):
    repo = "second"
    make_skill_repo(
        s8_repos,
        repo,
        skill_dir="packages/local",
        eval_dir="offline/local",
        sealed_path="evidence/frozen",
        entry_script="packages/local/scripts/entry",
    )
    monkeypatch.setenv("BWD_SKILL_REPO_IDS", json.dumps([repo, GENERIC]))
    timings = {}
    monkeypatch.setattr(EvalServiceMock, "package_durations", timings, raising=False)
    with client_factory() as http:
        configure_two_skills(http, repo, "packages/local", "offline/local", "evidence/frozen")
        _, ds = freeze_shared_dataset(http)
        base_a = baseline_candidate(http, s8_repos)
        base_proposal = checked(
            manual(
                http,
                s8_repos,
                "packages/local/scripts/entry",
                repo=repo,
                skill_id="local-multi",
                change=lambda old: old.replace("# Local validation", "echo baseline"),
            )
        )
        checked(review(http, base_proposal))
        base_b = checked(verify(http, base_proposal))
        a = proof(http, s8_repos)
        p = checked(
            manual(
                http,
                s8_repos,
                "packages/local/scripts/entry",
                repo=repo,
                skill_id="local-multi",
                change=lambda old: old.replace("# Local validation", "echo validated"),
            )
        )
        assert p["status"] == "pending_review", p["blocking_error"]
        checked(
            review(http, p, confirmed_clause_ids=[i["behavior_id"] for i in p["spec_review_items"]])
        )
        b = checked(verify(http, p))
        results = {}
        for baseline, r in ((base_a, a), (base_b, b)):
            assert baseline["skill_id"] == r["skill_id"]
            digest = baseline["enterprise_bundle_sha256"]
            timings[digest] = 1800
            key = r["skill_id"]
            candidate = r["enterprise_bundle_sha256"]
            assert candidate != digest
            timings[candidate] = 900
            body = standard_body(
                ds,
                r,
                key,
                skill_id=key,
            ) | dict(
                baseline_skill_ref=dict(
                    generic_skill_sha256=baseline["generic_skill_sha256"],
                    skill_download_config=coords(baseline),
                    enterprise_bundle_sha256=digest,
                ),
            )
            checked(http.post(POST, json=body))
            detail = checked(http.get(POST + "/" + key))
            assert {
                (x["arm"], x["actual_enterprise_bundle_sha256"], x["duration_sec"])
                for x in detail["runs"]
            } == {("baseline", digest, 1800), ("candidate", candidate, 900)}
            assert detail["gate_status"] == "PASS"
            results[key] = dict(baseline=baseline, receipt=r, request=body, detail=detail)
        evidence("two-natural-passes", results)


@pytest.mark.parametrize("field", ["verified_eval_commit", "sealed_evidence_sha256"])
def test_stale_proof(http, s8_repos, engine, field):
    from sqlalchemy.orm import Session

    from bwd.kernel.models import S8CheckReceipt

    body = prepare(http, s8_repos)
    with Session(engine) as db, db.begin():
        receipt = db.get_one(S8CheckReceipt, body["s8b_receipt_id"])
        receipt.verified_baseline_json = receipt.verified_baseline_json | {
            field: "0" * len(receipt.verified_baseline_json[field])
        }
    refused(http, engine, body)
