from eval_fixtures import sample
from s8_fixtures import bind, candidate, checked
from skill_fixtures import DEFAULT, EVAL, MR, VERSION, bind_scope, exchange, register
from sqlalchemy import text


def add(http, key, owner="alpha", entry=MR, tier="product", grade="p1_core", **fields):
    body = sample(
        key,
        product_id=owner,
        entry_scenario=entry,
        status="active",
        is_must_pass=grade == "p0_must_pass",
    ).model_dump(mode="json")
    return checked(
        http.post(
            EVAL + "/samples", json=body | dict(sample_tier=tier, sample_grade=grade, **fields)
        )
    )


def trials(engine, batch):
    with engine.connect() as db:
        return db.scalar(
            text("SELECT count(*) FROM legacy_eval.eval_runs WHERE batch_run_id=:id"), {"id": batch}
        )


def submission(dataset, receipt, batch, **fields):
    skill = {k: receipt[k] for k in ("generic_skill_sha256", "enterprise_bundle_sha256")}
    return bind(
        dict(
            dataset_version=dataset["dataset_version"],
            dataset_manifest_sha256=dataset["manifest_sha256"],
            batch_run_id=batch,
            optimization_goal="efficiency",
            gate_rule_version="v1",
            baseline_skill_ref=skill,
            **fields,
        ),
        receipt,
    )


def test_two_previews_independent_p0_and_receipt_identity(http, engine, s8_repos, snapshot):
    receipt = candidate(http, s8_repos)
    register(http, "alpha-version", (MR, VERSION))
    register(http, "beta")
    bind_scope(http, "beta", MR, "product", product_id="beta")
    bind_scope(
        http, "alpha-version", VERSION, "repo", product_id="alpha", project_id="core", repo_id="r"
    )
    # MR belongs to default, even though the very same product has a version binding.
    add(http, "generic", "shared", tier="generic", grade="p0_must_pass")
    add(http, "alpha-mr", grade="p0_must_pass")
    add(http, "beta-p0", "beta", grade="p0_must_pass")
    add(http, "ancestor", entry=VERSION, grade="p0_must_pass")
    add(
        http,
        "project-ancestor",
        entry=VERSION,
        tier="project",
        project_id="core",
        grade="p0_must_pass",
    )
    add(http, "ordinary", entry=VERSION, tier="repo", project_id="core", repo_id="r")

    def freeze(name, ids=None):
        return checked(
            http.post(EVAL + "/datasets/freeze", json={"dataset_version": name, "sample_ids": ids})
        )

    dataset = freeze("all")
    previews = {}
    for key, expected in [
        (DEFAULT, {"generic", "alpha-mr"}),
        ("alpha-version", {"generic", "ancestor", "project-ancestor", "ordinary"}),
    ]:
        body = dict(skill_id=key, dataset_version="all", is_standard_release=True)
        response = http.post(EVAL + "/samples/query", json=body)
        assert {s["sample_id"] for s in checked(response)["deduped_samples"]} == expected
        assert checked(http.post(EVAL + "/samples/query", json=body)) == response.json()
        previews[key] = exchange(response)
    ok = http.post(
        EVAL + "/batches", json=submission(dataset, receipt, "standard", skill_id=DEFAULT)
    )
    assert ok.status_code == 200, ok.text
    policy = ok.json()["selection_policy_json"]
    assert policy["policy_version"] == "v2" and policy["required_scoped_p0_refs"] == [
        {"sample_id": "alpha-mr", "sample_version": 1}
    ]
    snapshot("two-skills-same-dataset", dict(previews=previews, submit=exchange(ok)))
    rejected = []
    for missing, ids in [("generic", ["alpha-mr"]), ("alpha-mr", ["generic"])]:
        small = freeze("missing-" + missing, ids)
        batch = "reject-" + missing
        response = http.post(EVAL + "/batches", json=submission(small, receipt, batch))
        assert response.status_code == 409 and missing in response.text
        assert trials(engine, batch) == 0
        rejected.append(dict(http=exchange(response), trials=trials(engine, batch)))
    snapshot("missing-scoped-p0-409", rejected)
    wrong = http.post(
        EVAL + "/batches", json=submission(dataset, receipt, "wrong", skill_id="beta")
    )
    assert wrong.status_code == 409 and trials(engine, "wrong") == 0
    snapshot(
        "cross-skill-s8b-409",
        dict(http=exchange(wrong), trials=trials(engine, "wrong"), receipt=receipt),
    )
    before = checked(http.get(EVAL + "/batches/standard"))
    bind_scope(http, "beta", MR, "product", product_id="alpha")
    after = checked(http.get(EVAL + "/batches/standard"))
    assert (before["gate_status"], before["gate_report_json"]) == (
        after["gate_status"],
        after["gate_report_json"],
    )


def test_product_authority_and_p0_write_lock(http, engine, snapshot):
    alpha = {"x-bwd-user": "alpha"}
    beta = {"x-bwd-user": "beta"}
    url = EVAL + "/samples"
    content = sample("own", is_must_pass=False, product_id="alpha").model_dump(mode="json")
    assert http.post(url, headers=alpha, json=content).status_code == 200
    assert http.patch(url + "/own", headers=alpha, json={"language": "cpp"}).status_code == 200
    p0 = add(http, "protected", grade="p0_must_pass")

    def read():
        with engine.connect() as db:
            return [
                dict(r)
                for r in db.execute(
                    text(
                        "SELECT to_jsonb(s) AS head, to_jsonb(v) AS version "
                        "FROM legacy_eval.eval_samples s JOIN legacy_eval.eval_sample_versions v "
                        "USING (sample_id) ORDER BY s.sample_id, v.sample_version"
                    )
                ).mappings()
            ]

    before = read()
    rejected = [
        http.post(url, headers=beta, json=content | {"product_id": "beta"}),
        http.patch(url + "/protected", headers=alpha, json={"status": "draft_unverified"}),
        http.post(
            url,
            headers=alpha,
            json=content | {"sample_id": p0["sample_id"], "scoring_spec_json": {}},
        ),
        http.post(
            url,
            headers=alpha,
            json=content
            | {"sample_id": "generic", "product_id": "shared", "sample_tier": "generic"},
        ),
        http.post(url, headers=alpha, json=content | {"source_task_id": "invisible"}),
        http.post(url + "/own/verify-repro", headers=alpha, json={"sample_version": 2}),
        http.post(EVAL + "/datasets/freeze", headers=alpha, json={"dataset_version": "x"}),
        http.post(EVAL + "/runs/no-run/cancel", headers=alpha),
    ]
    assert [r.status_code for r in rejected] == [403] * len(rejected)
    assert before == read()
    snapshot(
        "p0-write-guard-403",
        dict(before=before, rejected=[exchange(r) for r in rejected], after=read()),
    )
