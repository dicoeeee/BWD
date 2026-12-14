"""11e review regressions. Each injected failure has a passing direct consumer."""

import json
from pathlib import Path
from typing import Any

import pytest

from .changes import inspect_diff
from .command import run
from .rules import API, GRAPH, WORKER, Rules
from .selection import select
from .test_selection import CORE, SRC, START, TESTS, git, put, snapshot

DIRECT = "tests/test_direct.py"
PEER = "tests/test_peer.py::test_peer"
TOOLS = API + "kb_tools.py"
ROUTE = """from fastapi import APIRouter
from bwd.core import pattern_titles

def tools_router():
    router = APIRouter()
    @router.post('/tools/graph')
    def graph():
        return pattern_titles()
    return router
"""
CLIENT = """from fastapi.testclient import TestClient
from bwd.apps.api.main import create_app
PREFIX = "/api/v1/kb"
def test_title():
    with TestClient(create_app()) as http:
        result = http.post(f"{PREFIX}/tools/graph")
        assert result.status_code == 200
        assert result.json() == "review title"
"""


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    for key in ("PYTEST_ARGS", "PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTHONWARNINGS"):
        monkeypatch.delenv(key, raising=False)
    git("init", "-q")
    put(".gitignore", ".local_runtime/\n__pycache__/\n")
    put(SRC + "__init__.py", "")
    put(CORE, START)
    put(TESTS + "test_peer.py", "def test_peer(): pass\n")
    put("backend/" + DIRECT, "from bwd import core\ndef test_type(): assert core\n")
    root = tmp_path / "backend"
    monkeypatch.setenv("PYTHONPATH", f"{root / 'src'}:{root / 'tests'}")
    return tmp_path


def exercise(
    root: Path, monkeypatch: pytest.MonkeyPatch, rules: Rules, code: int
) -> dict[str, Any]:
    before = git("status", "--porcelain=v1", "-uall")
    monkeypatch.chdir(root / "backend")
    actual = run("", rules)
    monkeypatch.chdir(root)
    assert before == git("status", "--porcelain=v1", "-uall")
    (report,) = root.glob(".local_runtime/affected/run-*/report.json")
    data: dict[str, Any] = json.loads(report.read_bytes())
    print("exit", actual, data["mode"], data["outcomes"], data["fallback"])
    assert data["selected"] == data["executed"] == len(data["outcomes"])
    assert actual == code, data
    return data


def graph_app() -> None:
    put(CORE, "def pattern_titles(): return 'review title'\n")
    put(TOOLS, ROUTE)
    put(API + "kb.py", "from .kb_tools import tools_router as build\n")
    put(
        API + "main.py",
        "from .kb import build\nfrom fastapi import FastAPI\n"
        "def create_app():\n    app = FastAPI()\n"
        "    app.include_router(build(), prefix='/api/v1/kb')\n    return app\n",
    )
    put(
        "backend/" + DIRECT,
        "from bwd.core import pattern_titles\n"
        "def test_type(): assert isinstance(pattern_titles(), str)\n",
    )


def test_graph_composed_url_fails_incremental_run(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    graph_app()
    put(TESTS + "test_composed.py", CLIENT)
    snapshot()
    put(CORE, "def pattern_titles(): return 'PAT-REVIEW'\n")
    report = exercise(sandbox, monkeypatch, {(TOOLS, GRAPH): (DIRECT,)}, 1)
    assert report["mode"] == "subset" and report["changed_paths"] == [CORE]
    assert report["outcomes"] == {
        DIRECT + "::test_type": "passed",
        "tests/test_composed.py::test_title": "failed",
    }


def test_dynamic_http_consumers_and_rule_text(sandbox: Path) -> None:
    graph_app()
    cases = {
        "concat": "PREFIX + '/tools/' + 'gr' + 'aph'",
        "prefix": "PREFIX + '/tools/graph'",
        "opaque": "make_url()",
        "formatted": "f'{PREFIX}/tools/{tool}'",
        "unknown": "prefix + suffix",
    }
    ids = [DIRECT + "::test_type", PEER]
    for label, expr in cases.items():
        put(TESTS + f"test_{label}.py", CLIENT.replace('f"{PREFIX}/tools/graph"', expr))
        ids.append(f"tests/test_{label}.py::test_title")
    put(TESTS + "client_factory.py", "from bwd.apps.api.main import create_app\nfactory=create_app")
    put(
        TESTS + "test_helper.py",
        "from client_factory import factory\ndef test_use(): probe(factory())",
    )
    put(
        TESTS + "test_alias.py",
        CLIENT.replace("result = http.post", "send = http.post\n        result = send").replace(
            'f"{PREFIX}/tools/graph"', "url()"
        ),
    )
    put(TESTS + "test_other.py", CLIENT.replace('f"{PREFIX}/tools/graph"', '"/api/v1/eval/runs"'))
    put(TESTS + "rules.py", "ROUTE = '/api/v1/kb/tools/graph'\n")
    put(TESTS + "test_rules.py", "from rules import ROUTE\ndef test_key(): assert ROUTE")
    ids += ["tests/test_helper.py::test_use", "tests/test_alias.py::test_title"]
    excluded = ["tests/test_rules.py::test_key", "tests/test_other.py::test_title"]
    snapshot()
    put(CORE, "def pattern_titles(): return 'bad'\n")
    plan = select(inspect_diff(sandbox), ids + excluded, {(TOOLS, GRAPH): (DIRECT,)})
    assert set(plan.ids) == set(ids) - {PEER}


@pytest.mark.parametrize("case", ["new_route", "task", "removed", "call", "ambiguous", "indirect"])
def test_registration_alias_full_plan(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: str
) -> None:
    worker = case in {"task", "call"}
    path = WORKER if worker else API + "review_route.py"
    if worker:
        old = (
            "from celery import Celery\napp = Celery('review', broker='memory://')\n"
            "def known(): pass\nold = app.task(name='known')(known)\n"
        )
        put(path, old)
        consumer = (
            "from bwd.apps.worker.main import app\n"
            "def test_task(): assert 'review.alias' in app.tasks\n"
        )
    else:
        old = "from fastapi import APIRouter\nrouter = APIRouter()\nflag = False\nverb = 'post'\n"
        consumer = (
            "from bwd.apps.api.review_route import router\n"
            "def test_routes(): assert "
            + ("not " if case == "removed" else "")
            + "any(r.path=='/review-alias' and 'POST' in r.methods for r in router.routes)"
        )
    put("backend/" + DIRECT, consumer)
    owner = "app.task" if worker else "router.post"
    key = "review.alias" if worker else "/review-alias"
    args = f"name='{key}'" if worker else repr(key)
    hook = f"register = {owner}\n"
    if case == "ambiguous":
        hook = "register = router.get if flag else router.post\n"
    if case == "indirect":
        hook = "register = getattr(router, verb)\n"
    body = f"@register({args})\ndef extra(): pass\n"
    if case in {"call", "indirect"}:
        body = f"def extra(): pass\nhandle = register({args})(extra)\n"
    if case == "removed":
        put(path, old + hook + body)
    snapshot()
    put(path, old if case == "removed" else old + hook + body)
    report = exercise(sandbox, monkeypatch, {(WORKER, "TASK known"): (DIRECT,)}, 0)
    output = capsys.readouterr().out
    print(output)
    for source in (str(report["warnings"]), output):
        assert "UNMAPPED_ENTRYPOINT" in source and path in source and key in source
    assert report["mode"] == "subset" and not report["fallback"]
    assert DIRECT + ("::test_task" if worker else "::test_routes") in report["outcomes"]
    assert PEER not in report["outcomes"]
    assert any("test_direct" in chain for chain in report["chains"])


def test_globals_forwarder_reaches_failure(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put(
        "backend/" + DIRECT,
        "from bwd.core import one\ndef test_type(): assert isinstance(one(),int)",
    )
    put(SRC + "facade.py", "from .core import one as number\n")
    put(
        SRC + "dispatch.py",
        "from .facade import number as evaluate\n"
        "def dispatched(): return globals()['evaluate']()\n",
    )
    put(
        TESTS + "test_downstream.py",
        "from bwd.dispatch import dispatched\ndef test_value(): assert dispatched() == 1",
    )
    snapshot()
    put(CORE, START.replace("1", "2"))
    report = exercise(sandbox, monkeypatch, {}, 1)
    assert report["mode"] == "subset" and PEER not in report["selected_ids"]
    assert report["outcomes"]["tests/test_downstream.py::test_value"] == "failed"


@pytest.mark.parametrize("expr", ["locals()", "vars()", "getattr(mod, key)", "handlers[key]()"])
def test_unsafe_transit_expands_branch(sandbox: Path, expr: str) -> None:
    put(SRC + "forward.py", f"from .core import one as ref\ndef call(): return {expr}")
    put(TESTS + "test_other.py", "from bwd.forward import call")
    snapshot()
    put(CORE, START.replace("1", "0"))
    ids = [DIRECT + "::test_type", "tests/test_other.py::test_case"]
    assert select(inspect_diff(sandbox), [*ids, PEER], {}).ids == ids


PLUGIN = """import pytest
def quota(): return 1
@pytest.fixture
def review_quota(): return quota()
"""


def test_root_plugin_injection_fails_full_run(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    put(TESTS + "review_plugin.py", PLUGIN)
    put(TESTS + "conftest.py", "pytest_plugins = ['review_plugin']\n")
    put(
        "backend/" + DIRECT,
        "from review_plugin import quota\ndef test_type(): assert isinstance(quota(),int)",
    )
    put(TESTS + "test_quota.py", "def test_quota(review_quota): assert review_quota == 1")
    snapshot()
    put(TESTS + "review_plugin.py", PLUGIN.replace("1", "2"))
    report = exercise(sandbox, monkeypatch, {}, 1)
    assert report["mode"] == "subset" and report["executed"] == 2
    assert report["outcomes"]["tests/test_quota.py::test_quota"] == "failed"
    assert "ROOT_FIXTURES backend/tests/conftest.py" in report["warnings"]


@pytest.mark.parametrize(
    "value", ["'review_plugin'", "('review_plugin',)", "['review_plugin']", "load_plugins()"]
)
def test_scoped_plugin_and_dynamic_fallback(sandbox: Path, value: str) -> None:
    put(TESTS + "review_plugin.py", PLUGIN)
    put(TESTS + "area/conftest.py", f"pytest_plugins = {value}\n")
    put("backend/" + DIRECT, "from review_plugin import quota")
    snapshot()
    put(TESTS + "review_plugin.py", PLUGIN.replace("1", "2"))
    wanted = [
        DIRECT + "::test_type",
        "tests/area/test_use.py::test_it",
        "tests/area/sub/test_x.py::test_x",
    ]
    plan = select(inspect_diff(sandbox), [*wanted, PEER], {})
    if value == "load_plugins()":
        assert not plan.fallback and "pytest_plugins" in str(plan.warnings)
    else:
        assert plan.ids == wanted and not plan.fallback


@pytest.mark.parametrize(
    "registration",
    [
        "reg = router.post\nalias = reg\n@alias('/late')\ndef late(): pass",
        "register = router.post\nregister = router.get\n@register('/late')\ndef late(): pass",
        "getattr(router, verb)('/late')(handler)",
        "reg = factory()\nreg('/late')(handler)",
        "register = getattr(router, name)\nregister('/late', handler)",
        "register = router.add_api_route\nregister('/late', endpoint)",
    ],
)
def test_unknown_registration_with_direct_test(sandbox: Path, registration: str) -> None:
    path = API + "indirect.py"
    put("backend/" + DIRECT, "from bwd.apps.api import indirect")
    snapshot()
    put(path, registration)
    ids = [DIRECT + "::test_direct", PEER]
    plan = select(inspect_diff(sandbox), ids, {})
    assert any("UNMAPPED_ENTRYPOINT" in r and path in r and "/late" in r for r in plan.warnings)
    assert plan.ids == ids[:1] and not plan.fallback


def test_mutated_plugin_declaration_is_unbounded(sandbox: Path) -> None:
    put(TESTS + "conftest.py", "pytest_plugins = []\npytest_plugins.append(get_plugin())")
    snapshot()
    put(CORE, START.replace("1", "0"))
    ids = [DIRECT + "::test_direct", PEER]
    plan = select(inspect_diff(sandbox), ids, {})
    assert not plan.fallback and any("pytest_plugins" in why for why in plan.warnings)


def test_only_proven_unrelated_helper_can_be_pruned(sandbox: Path) -> None:
    graph_app()
    put(
        TESTS + "helpers.py",
        "from fastapi.testclient import TestClient\nfrom bwd.apps.api.main import create_app\n"
        "import pytest\n@pytest.fixture\ndef session():\n"
        "    with TestClient(create_app()) as http: yield http\n"
        "OTHER = '/api/v1/workbench'\ndef save(http): return http.post(OTHER + '/save')\n"
        "def unknown(http): return delegate(http)\n",
    )
    for op in ("save", "unknown"):
        put(
            TESTS + f"test_{op}.py",
            f"from helpers import session, {op}\ndef test_request(session): {op}(session)\n",
        )
    put(
        TESTS + "test_mixed.py",
        CLIENT.split("    with")[0]
        + "    http = TestClient(create_app())\n"
        + "    http.post('/other')\n    delegate(http)\n",
    )
    snapshot()
    put(CORE, "def pattern_titles(): return 'bad'\n")
    wanted = [
        DIRECT + "::test_type",
        "tests/test_mixed.py::test_title",
        "tests/test_unknown.py::test_request",
    ]
    inventory = [*wanted, PEER, "tests/test_save.py::test_request"]
    plan = select(inspect_diff(sandbox), inventory, {(TOOLS, GRAPH): (DIRECT,)})
    assert plan.ids == wanted


@pytest.mark.parametrize(
    "reg",
    [
        "attach = getattr(app, verb)\nattach(handler)",
        "attach = router.post if flag else router.get\nattach(PATH, handler)",
        "getattr(app, verb)(handler)",
    ],
)
def test_unknown_registration_without_literal(sandbox: Path, reg: str) -> None:
    put("backend/" + DIRECT, "from bwd.apps.worker import main")
    put(WORKER, "def handler(): pass\n")
    snapshot()
    put(WORKER, "def handler(): pass\n" + reg)
    ids = [DIRECT + "::test_direct", PEER]
    plan = select(inspect_diff(sandbox), ids, {})
    assert any(
        all(t in w for t in ("UNMAPPED_ENTRYPOINT", WORKER, "handler")) for w in plan.warnings
    )
    assert plan.ids == ids[:1] and not plan.fallback
