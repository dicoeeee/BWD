"""Real collection, execution and Git state in disposable 11f repositories."""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from .changes import inspect_diff
from .command import run
from .rules import API, Rules
from .selection import Selection, select
from .test_selection import CORE, START, TESTS, git, put, snapshot

PARAMS = """import os, pytest
@pytest.mark.parametrize('value', ['main', 'head', 'old', 'topic'])
def test_value(value):
    if value == os.getenv("SKIP_CASE"): pytest.skip("deferred")
    assert value != os.getenv("FAIL_CASE")
"""
FILE = "tests/test_values.py"
SECOND = "tests/test_secondary.py"
OTHER = "tests/test_unrelated.py"
SMOKE = "tests/contracts/test_health.py::test_core"
SECONDARY = SECOND + "::test_secondary"
STATE = Path("../.local_runtime/affected/last-failed.json")
HISTORY = Path("../.local_runtime/parallel/times.json")


def node(value: str) -> str:
    return f"{FILE}::test_value[{value}]"


@pytest.fixture
def mini(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "a"
    root.mkdir()
    monkeypatch.chdir(root)
    for name in ("PYTEST_ARGS", "PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTHONWARNINGS"):
        monkeypatch.delenv(name, raising=False)
    git("init", "-q", "-b", "main")
    put(".gitignore", ".local_runtime/\n__pycache__/\n")
    put(CORE, START)
    put("backend/" + FILE, PARAMS)
    put("backend/" + SECOND, "def test_secondary(): pass\n")
    put("backend/" + OTHER, "def test_unrelated(): pass\n")
    put(TESTS + "contracts/test_health.py", "def test_core(): pass\n")
    put(TESTS + "test_core.py", "def test_owner(): pass\n")
    snapshot()
    monkeypatch.chdir(root / "backend")
    return root


def probe(exit_code: int = 0, ref: str = "", rules: Rules | None = None) -> dict[str, Any]:
    base = STATE.parent
    runs = set(base.glob("run-*"))
    status = git("status", "--porcelain=v1", "-uall")
    history = HISTORY.read_bytes() if HISTORY.exists() else None
    actual = run(ref, rules or {})
    assert git("status", "--porcelain=v1", "-uall") == status
    assert (HISTORY.read_bytes() if HISTORY.exists() else None) == history
    (path,) = set(base.glob("run-*")) - runs
    report: dict[str, Any] = json.loads((path / "report.json").read_bytes())
    print(Path.cwd(), "exit", actual, "state", STATE.read_text() if STATE.exists() else None)
    print(json.dumps(report, ensure_ascii=False))
    assert actual == exit_code
    if not actual and report["mode"] != "none":
        assert report["selected"] == report["executed"] == len(report["outcomes"])
        assert set(report["selected_ids"]) == set(report["outcomes"])
    return report


def test_mixed_rename_untracked_branch_and_history(mini: Path) -> None:
    base = git("rev-parse", "HEAD")
    git("mv", FILE, "tests/test_after.py")
    snapshot()
    put(SECOND, "def test_secondary(): assert True")
    git("add", SECOND)
    put(FILE.replace("values", "new"), PARAMS)
    put("../" + CORE, START.replace("1", "4"))
    put(str(HISTORY), "{")
    data = probe(ref=base)
    assert data["baseline"] == base
    assert data["priorities"] == {"P0": 9, "P1": 1, "P2": 0, "P3": 0}
    assert data["history"] == "invalid" and data["budget_seconds"] == 90
    assert data["estimated_seconds"] > 0 and data["worker_seconds"]
    assert data["branch_key"] == "refs/heads/main"


def test_planning_keeps_reasons_and_prices_actual_bins(mini: Path) -> None:
    ids = [node("old"), SECONDARY, SMOKE, node("head")]
    plan = Selection()
    plan.add(ids[:1], "direct", 2)
    plan.add(ids[:1], "changed", 0)
    plan.add(ids[1:2], "contract", 1)
    plan.add(ids[2:3], "integration", 3)
    plan.add(ids[3:], "fixture", 2)
    assert plan.reasons[ids[0]] == ["direct", "changed"]
    from .budget import choose

    weights = dict.fromkeys(ids, 16.0)
    result = choose(plan, ids, weights, 1)
    assert result == choose(plan, ids, weights, 1)
    assert result["selected_ids"] == ids[:2]
    assert result["omitted"]["budget"] == 2
    assert result["estimated_seconds"] > 32
    assert choose(plan, ids, weights, 2)["selected_ids"] == ids
    weights[ids[1]] = 150
    excess = choose(plan, ids, weights, 1)
    assert excess["selected_ids"] == ids[:2]
    assert "P0" in excess["over_budget"] and "P1" in excess["over_budget"]
    weights = dict.fromkeys(ids, 12.0)
    assert choose(plan, ids, weights, 1)["selected_ids"] == [ids[0], ids[1], ids[3]]


def test_fail_clean_skip_collection_and_fix(mini: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = "refs/heads/main"
    monkeypatch.setenv("FAIL_CASE", "main")
    put(FILE, PARAMS + "# change")
    first = probe(1)
    assert first["history"] == "missing"
    assert json.loads(STATE.read_text())[key] == [node("main")]
    saved = STATE.read_bytes()
    put(FILE, PARAMS)
    assert probe()["status"] == "NO_APPLICABLE_CHANGES"
    put("../docs/info.md", "docs")
    assert probe()["executed"] == 0
    put(SECOND, "raise ValueError('collect')")
    assert "collect" in probe(1)["error"]
    put(SECOND, "def test_secondary(): pass  # other")
    monkeypatch.setenv("SKIP_CASE", "main")
    assert probe(1)["skip_reasons"] == {node("main"): "deferred"}
    monkeypatch.delenv("SKIP_CASE")
    assert STATE.read_bytes() == saved
    assert probe(1)["retested"] == [node("main")]
    monkeypatch.delenv("FAIL_CASE")
    fixed = probe()
    assert fixed["selected"] == 2 and fixed["priorities"]["P0"] == 2
    assert fixed["resolved"] == [node("main")] and not json.loads(STATE.read_text()).get(key)


def test_branch_keys_and_clone(mini: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old = git("rev-parse", "HEAD")
    put("../README.md", "next")
    git("add", "../README.md")
    snapshot()
    head = git("rev-parse", "HEAD")
    sibling = mini.parent / "b"
    shutil.copytree(mini, sibling)
    keys = [
        ("main", "refs/heads/main", "main"),
        (head, "detached:" + head, "head"),
        (old, "detached:" + old, "old"),
        ("topic", "refs/heads/topic", "topic"),
    ]
    git("branch", "topic")
    for ref, key, value in keys:
        git("checkout", "-q", ref)
        monkeypatch.setenv("FAIL_CASE", value)
        put(FILE, PARAMS + "# edit")
        report = probe(1, old)
        assert report["branch_key"] == key and report["retested"] == []
        put(FILE, PARAMS)
    monkeypatch.delenv("FAIL_CASE")
    monkeypatch.chdir(sibling / "backend")
    put(SECOND, "def test_secondary(): pass # new")
    assert probe()["selected_ids"] == [SECONDARY]
    monkeypatch.chdir(mini / "backend")
    put(SECOND, "def test_secondary(): pass # new")
    for ref, key, value in reversed(keys):
        git("checkout", "-q", ref)
        if ref == "main":
            put(OTHER, "def test_unrelated(): pass # commit")
            snapshot()
            put(SECOND, "def test_secondary(): pass # again")
        data = probe()
        assert data["branch_key"] == key and data["retested"] == [node(value)]
        assert data["resolved"] == [node(value)]


def test_missing_and_interrupted(mini: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put(FILE, PARAMS + "# edited")
    monkeypatch.setenv("FAIL_CASE", "main")
    probe(1)
    monkeypatch.delenv("FAIL_CASE")
    saved = STATE.read_bytes()
    put(SECOND, "def test_secondary(): raise KeyboardInterrupt")
    assert probe(1)["error"]
    assert STATE.read_bytes() == saved
    put(SECOND, "def test_secondary(): pass # fixed")
    put(FILE, PARAMS.replace("def test_value", "def test_updated"))
    assert probe()["missing_failed"] == [node("main")]


@pytest.mark.parametrize("mode", ["unknown", "unmapped", "invalid", "root", "global", "bad-ref"])
def test_scoped_warning_or_high_risk(mini: Path, mode: str) -> None:
    rules: Rules = {}
    marker = ""
    if mode == "unknown":
        put("../fixtures/budget.md", "fixture")
        marker = "UNKNOWN_IMPACT"
    if mode == "unmapped":
        put("../" + API + "new.py", "@router.post('/x')\ndef new(): pass")
        marker = "UNMAPPED_ENTRYPOINT"
    if mode == "invalid":
        rules[CORE, "DI test"] = ("tests/missing.py",)
        marker = "INVALID_MAPPING_TARGET"
    if mode == "root":
        put("src/bwd/__init__.py", "")
        put("tests/conftest.py", "import sys\nsys.path.insert(0, 'src')\nfrom bwd.core import one")
        snapshot()
        marker = "ROOT_FIXTURES"
    if mode == "global":
        put("tests/conftest.py", "# high risk")
        put("src/bwd/kernel/settings.py", "# global")
    put("../" + CORE, START.replace("1", "4"))
    put(SECOND, "def test_secondary(): pass # edited")
    data = probe(ref="absent" if mode == "bad-ref" else "", rules=rules)
    if not marker:
        assert data["mode"] == "full" and data["selected"] == data["total"]
        assert len(data["fallback"]) == (2 if mode == "global" else 1)
    else:
        assert not data["fallback"] and marker in str(data["warnings"])
        assert data["mode"] == "subset" and data["selected"] < data["total"]
        assert {SECONDARY, "tests/test_core.py::test_owner", SMOKE} <= data["outcomes"].keys()


@pytest.mark.parametrize("case", ["no_match", "empty", "crash", "cleanup", "collection"])
def test_abnormal_exit(mini: Path, case: str) -> None:
    if case == "empty":
        for path in Path("tests").rglob("test_*.py"):
            path.write_text("# empty")
    elif case == "no_match":
        Path("tests/contracts/test_health.py").unlink()
        snapshot()
        put("../unknown", "unknown")
    elif case == "cleanup":
        put(
            SECOND,
            """def test_secondary():
    import sys, types
    def fail(): raise RuntimeError('cleanup')
    registry = types.SimpleNamespace(verify_cleanup=fail, databases=[], buckets=[])
    sys.modules['runtime_resources'] = types.SimpleNamespace(created=registry)
""",
        )
    elif case == "crash":
        put(SECOND, "def test_secondary(): import os; os._exit(23)")
        put(OTHER, "def test_unrelated(): pass # peer")
    else:
        put(SECOND, "raise RuntimeError('collection')")
    report = probe(1)
    assert report["status"] == "FAILED" and report["error"]
    if case == "crash":
        assert report["outcomes"][OTHER + "::test_unrelated"] == "passed"
    if case == "cleanup":
        assert "cleanup" in report["error"]


def test_parse_error_cannot_remove_mandatory(mini: Path) -> None:
    put(SECOND, "def test_secondary(): pass # edit")
    put("../" + CORE, "def (")
    ids = [SECONDARY, SMOKE, "tests/test_core.py::test_owner"]
    result = select(inspect_diff(mini), ids, {})
    assert result.ids == ids and result.warnings and not result.fallback
    assert result.priority[SECONDARY] == 0


def test_budget_never_interrupts_mandatory_and_defers_integration(mini: Path) -> None:
    put(SECOND, "def test_secondary(): pass # modified")
    put("../" + CORE, START.replace("1", "4"))
    owner = "tests/test_core.py::test_owner"
    weights = {SECONDARY: 100, owner: 110}
    put(str(HISTORY), json.dumps(weights))
    data = probe(rules={(CORE, "DI optional"): (OTHER,)})
    assert data["history"] == "loaded" and data["over_budget"]
    assert data["outcomes"] == {SECONDARY: "passed", owner: "passed"}
    assert data["omitted_ids"] == [OTHER + "::test_unrelated"]


@pytest.mark.parametrize("fault", ["missing", "duplicate", "unexpected"])
def test_worker_corruption_is_not_a_pass(mini: Path, fault: str) -> None:
    put(
        SECOND,
        f"""import atexit, json, pathlib
def test_secondary(pytestconfig):
    path = pathlib.Path(pytestconfig.getoption('basetemp')).parent / 'report.json'
    def corrupt():
        data = json.loads(path.read_text())
        rows = data['phases']
        if '{fault}' == 'missing':
            rows.clear()
        elif '{fault}' == 'duplicate':
            rows.extend(rows[:])
        else:
            for row in rows:
                row[0] = 'tests/test_unexpected.py::test_new'
        path.write_text(json.dumps(data))
    atexit.register(corrupt)
""",
    )
    report = probe(1)
    assert fault in report["error"]
