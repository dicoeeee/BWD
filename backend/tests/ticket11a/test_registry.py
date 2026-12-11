from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from s8_fixtures import checked
from skill_fixtures import DEFAULT, MR, SKILLS, VERSION, bind_scope, definition, exchange, register
from sqlalchemy.exc import IntegrityError


def race(call1, call2):
    ready = Barrier(2)

    def run(call):
        ready.wait(timeout=5)
        return call().status_code

    with ThreadPoolExecutor(2) as pool:
        return sorted(pool.map(run, (call1, call2)))


def test_binding_visibility_resolution_and_validation(http, snapshot):
    register(http, "private", access_scope="product:alpha")
    path = SKILLS + "/private"
    assert (
        http.post(
            path + "/bindings", json=dict(entry_scenario=MR, scope_level="global")
        ).status_code
        == 409
    )
    binding = bind_scope(http, "private", MR, "project", product_id="alpha", project_id="core")
    bind_scope(http, "private", MR, "project", product_id="alpha", project_id="other")
    bind_scope(http, DEFAULT, MR, "repo", product_id="alpha", project_id="core", repo_id="r")
    alpha = {"x-bwd-user": "alpha"}
    beta = {"x-bwd-user": "beta"}
    detail = http.get(path, headers=alpha)
    rows = checked(http.get(path + "/bindings", headers=alpha))
    assert checked(detail)["bindings"] == rows and [r["binding_id"] for r in rows] == [
        binding["binding_id"]
    ]
    assert http.get(path, headers=beta).status_code == 404
    q = dict(entry_scenario=MR, product_id="alpha", project_id="core")
    resolve = http.get(SKILLS + "/resolve", params=q, headers=alpha)
    assert checked(resolve)["skill_id"] == "private"
    assert (
        checked(http.get(SKILLS + "/resolve", params=q | {"repo_id": "r"}, headers=alpha))[
            "skill_id"
        ]
        == DEFAULT
    )
    assert http.get(SKILLS + "/resolve", params=q, headers=beta).status_code == 404
    assert http.patch(path, json={"display_name": "renamed"}, headers=alpha).status_code == 403
    for fields in (
        {"supported_entry_scenarios": [MR, MR]},
        {"skill_dir": "../secret"},
        {"git_repo_id": "unlisted"},
        {"eval_dir": "evals"},
    ):
        assert http.post(SKILLS, json=definition("invalid") | fields).status_code in (409, 422)
    snapshot("skills-bindings", [exchange(detail), exchange(resolve)])


@pytest.mark.parametrize(
    "change",
    [
        {"status": "archived"},
        {"supported_entry_scenarios": [MR]},
        {"access_scope": "product:alpha"},
    ],
)
def test_activate_races_skill_change(http, change):
    register(http, "other", (MR, VERSION))
    path = SKILLS + "/other"
    b = bind_scope(http, "other", VERSION, "global", status="inactive")
    assert race(
        lambda: http.patch(path, json=change),
        lambda: http.patch(path + "/bindings/" + b["binding_id"], json={"status": "active"}),
    ) == [200, 409]


def test_concurrent_null_scope_and_database_checks(http, engine):
    register(http, "version", (VERSION,))
    url = SKILLS + "/version/bindings"

    def create():
        return http.post(url, json=dict(entry_scenario=VERSION, scope_level="global"))

    assert race(create, create) == [200, 409]
    for statement in (
        "UPDATE skills SET supported_entry_scenarios=ARRAY['mr_pipeline','mr_pipeline']",
        "UPDATE skills SET supported_entry_scenarios=ARRAY['garbage']",
        "UPDATE skills SET supported_entry_scenarios=ARRAY[NULL]::text[]",
        "UPDATE skill_bindings SET scope_level='product', product_id=''",
    ):
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.exec_driver_sql(statement)


def test_registry_rejects_reused_platform_name_and_unsafe_baseline(http, tmp_path):
    from bwd.kernel.skills import check_tree_path

    register(http, "retired")
    assert http.patch(SKILLS + "/retired", json={"status": "archived"}).status_code == 200
    assert (
        http.post(SKILLS, json=definition("replacement", platform_a_name="retired")).status_code
        == 409
    )
    for invalid in ("refs/tags/candidate-local", "candidate-s8-proof"):
        res = http.post(SKILLS, json=definition("untrusted", verified_ref=invalid))
        assert res.status_code in (409, 422)
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    for path in ("link", "link/file", "../real", "/absolute", ".git/config"):
        with pytest.raises(ValueError):
            check_tree_path(tmp_path, path)


def test_active_private_project_never_binds_to_sibling_or_ancestor(http):
    register(http, "private-project", access_scope="project:alpha/core")
    for fields in [
        dict(scope_level="global"),
        dict(scope_level="product", product_id="alpha"),
        dict(scope_level="project", product_id="alpha", project_id="gateway"),
        dict(scope_level="repo", product_id="beta", project_id="core", repo_id="r"),
    ]:
        result = http.post(
            SKILLS + "/private-project/bindings", json={"entry_scenario": MR, **fields}
        )
        assert result.status_code == 409
