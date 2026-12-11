import pytest
from s8_fixtures import CAT, GENERIC, SKILL, WB, candidate, checked, manual, review
from skill_fixtures import DEFAULT, EVAL, MR, SKILLS, bind_scope, definition, exchange, register
from sqlalchemy import update
from test_tiered import add, submission, trials

from bwd.adapters.git import git
from bwd.kernel.models.skills import Skill

SUITE = {
    "eval_dir": "evals/ci-self-healing",
    "sealed_evidence_path": "evals/ci-self-healing/sealed",
}


@pytest.mark.parametrize(
    "field,file",
    [
        ("skill_dir", SKILL),
        ("eval_dir", CAT),
        ("sealed_evidence_path", SUITE["sealed_evidence_path"] + "/result.json"),
    ],
)
def test_files_are_rejected_on_skill_create_and_update(http, field, file):
    url = SKILLS + "/valid"
    register(http, "valid", **SUITE)
    original = checked(http.get(url))
    create = http.post(SKILLS, json=definition("invalid") | SUITE | {field: file})
    update = http.patch(url, json={field: file})
    assert (create.status_code, update.status_code) == (409, 409)
    assert http.get(SKILLS + "/invalid").status_code == 404
    assert checked(http.get(url)) == original


def test_linked_directories_in_verified_git_tree_are_rejected(http, s8_repos):
    # Publish a symlink only to the disposable fixture's bare repository.
    tree = s8_repos.root / GENERIC
    (tree / "linked-suite").symlink_to(SUITE["eval_dir"], target_is_directory=True)
    git(tree, "add", "linked-suite")
    git(tree, "commit", "-qm", "Fixture with a linked directory")
    ref = "refs/bwd/linked-suite"
    git(tree, "push", str(s8_repos.root / (GENERIC + ".git")), "HEAD:" + ref)

    register(http, "valid", **SUITE)
    url = SKILLS + "/valid"
    original = checked(http.get(url))
    for fields in (
        {"skill_dir": "linked-suite", "verified_ref": ref},
        {"eval_dir": "linked-suite", "verified_eval_ref": ref},
        {"sealed_evidence_path": "linked-suite/sealed", "verified_eval_ref": ref},
    ):
        create = http.post(SKILLS, json=definition("invalid") | SUITE | fields)
        patch = http.patch(url, json=fields)
        assert (create.status_code, patch.status_code) == (409, 409)
        assert "Symbolic link" in create.text and "Symbolic link" in patch.text
    assert http.get(SKILLS + "/invalid").status_code == 404
    assert checked(http.get(url)) == original


@pytest.mark.parametrize("stored", [False, True], ids=["registration", "old-record"])
def test_file_suite_cannot_unlock_s8b_or_standard_dispatch(
    http, engine, s8_repos, snapshot, stored
):
    proof = candidate(http, s8_repos)
    fresh = checked(manual(http, s8_repos, change=lambda old: old + "核对最新的回执。\n"))
    checked(review(http, fresh))
    url = SKILLS + "/" + DEFAULT
    checked(
        http.patch(url, json=dict(eval_dir=None, sealed_evidence_path=None, verified_eval_ref=None))
    )
    add(http, "suite-sample")
    dataset = checked(http.post(EVAL + "/datasets/freeze", json={"dataset_version": "suite-ds"}))
    fields = SUITE | {"eval_dir": CAT}
    if stored:
        # A record accepted by the previous registry can already exist when the fix starts.
        with engine.begin() as db:
            db.execute(update(Skill).where(Skill.skill_id == DEFAULT).values(**fields))
        patch = http.patch(url, json={"display_name": "Old file suite"})
    else:
        patch = http.patch(url, json=fields)
    verify = http.post(WB + "/s8b/verify", json={"proposal_ids": [fresh["proposal_id"]]})
    batch = http.post(EVAL + "/batches", json=submission(dataset, proof, "file-suite"))
    count = trials(engine, "file-suite")
    assert (patch.status_code, verify.status_code, batch.status_code, count) == (409, 409, 409, 0)
    assert checked(http.get(url))["eval_dir"] == (CAT if stored else None)
    proposals = checked(http.get(WB + "/proposals"))
    assert (
        next(p["status"] for p in proposals if p["proposal_id"] == fresh["proposal_id"])
        == "approved"
    )
    snapshot(
        "stored-file-suite" if stored else "file-suite-admission",
        dict(update=exchange(patch), s8b=exchange(verify), batch=exchange(batch), trials=count),
    )


@pytest.mark.parametrize("kind", ["skill", "binding"])
def test_registration_rejects_unaddressable_ids(http, kind, snapshot):
    invalid = [
        "a/b",
        "a b",
        "a\tb",
        "a\n",
        "resolve",
        "bindings",
        ".",
        "..",
        "a\\b",
        "a?b",
        "a#b",
        "a%2Fb",
        "a\x01b",
    ]
    responses = {}
    examples = []
    for index, key in enumerate(invalid):
        if kind == "skill":
            response = http.post(SKILLS, json=definition("valid-" + str(index)) | {"skill_id": key})
        else:
            response = http.post(
                SKILLS + "/" + DEFAULT + "/bindings",
                json=dict(
                    binding_id=key,
                    scope_level="global",
                    entry_scenario=MR,
                    status="inactive",
                ),
            )
        responses[key] = response.status_code
        if key in ("a/b", "resolve", "bindings"):
            examples.append(exchange(response))
    assert responses == dict.fromkeys(invalid, 422)
    rows = checked(http.get(SKILLS if kind == "skill" else f"{SKILLS}/{DEFAULT}/bindings"))
    assert not set(invalid).intersection(r[kind + "_id"] for r in rows)
    snapshot(kind + "-id-validation", dict(statuses=responses, examples=examples))


def test_valid_registry_ids_round_trip_through_http(http):
    key, binding_id = "编译.v2_1-rc", "alpha.项目_1"
    register(http, key, display_name="Build helper", verified_ref="refs/bwd/seed")
    url = f"{SKILLS}/{key}"
    binding = bind_scope(http, key, MR, "product", product_id="alpha", binding_id=binding_id)
    assert key in {s["skill_id"] for s in checked(http.get(SKILLS))}
    assert checked(http.get(url))["bindings"] == checked(http.get(url + "/bindings")) == [binding]
    assert (
        checked(http.patch(url, json={"display_name": "Updated helper"}))["display_name"]
        == "Updated helper"
    )
    response = http.patch(url + "/bindings/" + binding_id, json={"status": "inactive"})
    assert checked(response)["status"] == "inactive"
    assert checked(http.get(url))["bindings"] == [response.json()]
