"""Real 11d collection and workers in tiny git fixtures with reviewed rules injected."""

import json
from pathlib import Path
from typing import Any

import pytest

from .command import run
from .rules import Rules
from .test_selection import CORE, START, TESTS, git, put, snapshot

API = "backend/src/bwd/apps/api/"
WORKER = "backend/src/bwd/apps/worker/main.py"
TARGET = "tests/test_live.py"
ROUTE = "@router.post('/old')\ndef route(): return one()\n"
TASK = "task = app.task(name='registered')(fn)\n"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    for option in ("PYTEST_ARGS", "PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTHONWARNINGS"):
        monkeypatch.delenv(option, raising=False)
    git("init", "-q")
    put(".gitignore", ".local_runtime/\n__pycache__/\n")
    put(CORE, START)
    put(TESTS + "test_live.py", "def test_a(): pass\n")
    put(TESTS + "test_peer.py", "def test_b(): pass\n")
    put(TESTS + "contracts/test_health.py", "def test_core(): pass\n")
    put(API + "registered.py", "from bwd.core import one\n" + ROUTE)
    put(WORKER, TASK)
    snapshot()
    monkeypatch.chdir(tmp_path / "backend")
    return tmp_path


def invoke(project: Path, code: int = 0, *, stale: bool = False, ref: str = "") -> dict[str, Any]:
    rules: Rules = {
        (API + "registered.py", "POST /old"): (TARGET,),
        (WORKER, "TASK registered"): ("tests/gone.py" if stale else TARGET,),
    }
    status = git("status", "--porcelain=v1", "-uall")
    assert run(ref, rules) == code
    assert status == git("status", "--porcelain=v1", "-uall")
    (root,) = (project / ".local_runtime/affected").glob("run-*")
    assert not (project / ".local_runtime/parallel").exists()
    data: dict[str, Any] = json.loads((root / "report.json").read_bytes())
    return data


@pytest.mark.parametrize("reason", ["clean", "docs_only"])
def test_no_change(project: Path, capsys: pytest.CaptureFixture[str], reason: str) -> None:
    if reason == "docs_only":
        put("../docs/guide.md", "text")
    report = invoke(project)
    output = capsys.readouterr().out
    assert report["status"] == "NO_APPLICABLE_CHANGES" and report["status"] in output
    assert report["reason"] == reason and reason in output and "pass" not in output.lower()
    assert report["selected"] == report["executed"] == 0
    assert report["excluded_paths"] == ([] if reason == "clean" else ["docs/guide.md"])
    assert not list(project.rglob("assigned.json"))


@pytest.mark.parametrize(
    "case,marker",
    [
        ("new", "POST /old"),
        ("task", "TASK extra"),
        ("renamed", "POST /old"),
        ("impact", "GET /extra"),
        ("removed", "GET /extra"),
        ("stale", "tests/gone.py"),
        ("markdown", "fixtures/sample.md"),
    ],
)
def test_full_fallback(
    project: Path, capsys: pytest.CaptureFixture[str], case: str, marker: str
) -> None:
    path = "../" + API + "registered.py"
    if case == "new":
        put("../" + API + "new file.py", ROUTE)
    elif case == "renamed":
        Path(path).rename("../" + API + "renamed.py")
    elif case == "task":
        put("../" + WORKER, TASK + "@app.task(name='extra')\ndef extra(): pass\n")
    elif case in {"impact", "removed"}:
        old = Path(path).read_text()
        put(path, old + "@router.get('/extra')\ndef extra(): pass")
        snapshot()
        put("../" + CORE, START.replace("1", "4"))
        if case == "removed":
            put(path, old)
    elif case == "stale":
        put("../" + CORE, START.replace("1", "4"))
    else:
        put("../fixtures/sample.md", "input")
    put("tests/test_peer.py", "def test_b(): assert True")
    report = invoke(project, stale=case == "stale")
    output = capsys.readouterr().out
    assert report["mode"] == "subset" and not report["fallback"]
    assert report["outcomes"]["tests/test_peer.py::test_b"] == "passed"
    assert report["outcomes"]["tests/contracts/test_health.py::test_core"] == "passed"
    if case in {"impact", "removed", "stale"}:
        assert report["outcomes"][TARGET + "::test_a"] == "passed"
    cause = str(report["warnings"])
    if case != "markdown":
        key = "INVALID_MAPPING_TARGET" if case == "stale" else "UNMAPPED_ENTRYPOINT"
        assert key in cause and key in output
        assert ("worker/main.py" if case in {"task", "stale"} else API) in cause
    assert marker in cause and marker in output
    print(output, report["outcomes"])


def test_committed_uses_merge_base(project: Path) -> None:
    base = git("rev-parse", "HEAD")
    put("../" + CORE, START.replace("1", "3"))
    snapshot()
    report = invoke(project, ref=base)
    assert report["baseline"] == base and report["mode"] == "subset"
    assert report["selected_ids"] == [TARGET + "::test_a"] and report["executed"] == 1


@pytest.mark.parametrize("error", ["", "failure", "crash", "collection"])
def test_untracked_parameters_and_failures(project: Path, error: str) -> None:
    body = {"": "pass", "failure": "assert False", "crash": "import os; os._exit(28)"}
    source = (
        "import pytest\n@pytest.mark.parametrize('x', [1,2], ids=['a :: b]', '空 格'])\n"
        f"def test_p(x): {body.get(error, 'pass')}\n"
    )
    put(
        "tests/test_new case.py", source if error != "collection" else "raise ValueError('collect')"
    )
    report = invoke(project, int(bool(error)))
    assert report["status"] == ("FAILED" if error else "PASSED")
    if error != "collection":
        assert report["mode"] == "subset" and report["selected"] == 2
    if error != "crash" and error != "collection":
        assert report["executed"] == 2
    if error:
        assert report["error"]
        print(error, report["error"])
