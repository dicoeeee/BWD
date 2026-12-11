import pytest
from eval_fixtures import sample
from gate_fixtures import GateBatch, receipt
from s8_fixtures import candidate, checked
from skill_fixtures import DEFAULT, EVAL, MR, bind_scope, exchange, register
from test_tiered import add, submission, trials


def test_ancestor_obligation_exact_version_and_policy_migrations(http, s8_repos, engine, snapshot):
    proof = candidate(http, s8_repos)
    register(http, "alpha-owner")
    bind_scope(http, "alpha-owner", MR, "product", product_id="alpha")
    bind_scope(http, DEFAULT, MR, "project", product_id="alpha", project_id="core")
    add(http, "ancestor-p0", grade="p0_must_pass")
    add(http, "target", tier="project", project_id="core")
    add(http, "outside", tier="project", project_id="other")
    responses = []
    for name, ids in [("small", ["target"]), ("old-version", ["ancestor-p0", "target"])]:
        ds = checked(
            http.post(EVAL + "/datasets/freeze", json=dict(dataset_version=name, sample_ids=ids))
        )
        if name == "old-version":
            changed = checked(http.patch(EVAL + "/samples/ancestor-p0", json=dict(language="go")))
            assert changed["sample_version"] == 2
        result = http.post(EVAL + "/batches", json=submission(ds, proof, name))
        assert result.status_code == 409
        expected = 2 if name == "old-version" else 1
        assert result.json()["detail"]["scoped_p0"] == [
            dict(sample_id="ancestor-p0", sample_version=expected)
        ]
        assert trials(engine, name) == 0
        responses.append(dict(http=exchange(result), trials=trials(engine, name)))
    snapshot("ancestor-p0-version-409", responses)
    checked(http.patch(EVAL + "/samples/outside", json={"expected_route": "policy_ban"}))
    ds = checked(http.post(EVAL + "/datasets/freeze", json=dict(dataset_version="with-migration")))
    migration = [
        dict(
            sample_id="outside",
            baseline_sample_version=1,
            candidate_sample_version=2,
            confirmed=True,
        )
    ]
    body = submission(ds, proof, "outside-fence", policy_migrations=migration)
    assert http.post(EVAL + "/batches", json=body).status_code == 409
    assert trials(engine, "outside-fence") == 0


def test_single_entry_language_build_and_delivery_goal(http):
    register(
        http,
        "local",
        ("local_compile",),
        applicable_languages=["go"],
        applicable_build_tools=["make"],
    )
    bind_scope(http, "local", "local_compile", "product", product_id="alpha")
    for key, language, build in [
        ("generic-ok", "go", "make"),
        ("wrong-lang", "java", "make"),
        ("wrong-build", "go", "maven"),
    ]:
        add(
            http,
            key,
            "shared",
            "local_compile",
            "generic",
            "p0_must_pass",
            language=language,
            build_tool=build,
        )
    add(http, "cross", entry="local_compile", custom_tags=["cross_scenario"])
    add(http, "target", entry="local_compile")
    ds = checked(http.post(EVAL + "/datasets/freeze", json={"dataset_version": "local-ds"}))
    query = dict(
        dataset_version=ds["dataset_version"],
        is_standard_release=True,
        skill_id="local",
        rules=[{"filters": {"sample_id": "target"}}],
    )
    rows = checked(http.post(EVAL + "/samples/query", json=query))["deduped_samples"]
    assert {r["sample_id"] for r in rows} == {"target", "generic-ok"}
    response = http.post(
        EVAL + "/samples/query", json=query | {"optimization_goal": "delivery_reliability"}
    )
    assert response.status_code in (409, 422)


@pytest.mark.parametrize("failed_tier", ["generic", "scoped"])
def test_neither_p0_tier_offsets_the_other(
    http, engine, storage, tmp_path, monkeypatch, failed_tier
):
    # All declared entries have a passing candidate. Only the P0 obligation fails.
    b = GateBatch(engine, storage, tmp_path, monkeypatch)
    for entry in ("local_compile", "local_log_download"):
        b.add(entry, entry_scenario=entry, custom_tags=["cross_scenario"])
    b.add(b.sample)
    b.add("generic", product_id="shared", is_must_pass=True)
    b.add("scoped", is_must_pass=True)
    b.start(extra_ids=("local_compile", "local_log_download", "generic", "scoped"))
    assert b.report().gate_status == "PASS"
    raw = b.get(sample_id=failed_tier)
    b.change(sample_id=failed_tier, host_receipt=receipt(raw, build_exit_code=2))
    final = b.report()
    report = final.gate_report_json
    assert not report["uncovered_slices"] and final.gate_status == "BLOCK"
    assert report["tier_breakdown"][failed_tier] == {"required": 1, "passed": 0}
    assert any(r["code"] == failed_tier.upper() + "_P0_FAIL" for r in report["gate_reasons"])


def test_cross_product_task_source_and_server_injected_actor(http, engine):
    from sqlalchemy.orm import Session
    from workbench_fixtures import task

    with Session(engine) as db, db.begin():
        task(db, "their-task", product="beta", project="web")
    url = EVAL + "/samples"
    headers = {"x-bwd-user": "alpha"}
    body = sample("my-p1", is_must_pass=False).model_dump(mode="json")
    assert (
        http.post(url, headers=headers, json=body | {"source_task_id": "their-task"}).status_code
        == 403
    )
    assert (
        http.post(
            url, headers=headers, json=body | {"actor": {"is_bwd_reviewer": True}}
        ).status_code
        == 422
    )
    assert (
        http.post(
            url, headers=headers, json=body | {"sample_tier": "project", "project_id": "other"}
        ).status_code
        == 403
    )
    assert (
        http.post(
            url, headers=headers, json=body | {"sample_tier": "project", "project_id": "core"}
        ).status_code
        == 200
    )
    assert (
        http.patch(url + "/my-p1", headers=headers, json={"project_id": "other"}).status_code == 403
    )
