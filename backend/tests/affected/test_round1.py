"""11f review. Assert raw pytest identities, real worker failures and retry state."""

import json
from pathlib import Path
from unicodedata import normalize

import pytest

from . import command
from .changes import Diff, inspect_diff
from .rules import API
from .test_feedback import SECOND, STATE, probe
from .test_feedback import mini as mini
from .test_selection import CORE, START, git, put, snapshot

KEY = "refs/heads/main"
CASES = """import pytest
@pytest.mark.parametrize("n", [1, 2], ids=["first::1", "last"])
def test_case(n): assert False
"""


def change_peer() -> None:
    put(SECOND, "def test_secondary(): pass  # local edit")


def pending() -> list[str]:
    return list(json.loads(STATE.read_bytes())[KEY])


@pytest.mark.parametrize("name", ["test_café.py", "test_left::right.py"])
@pytest.mark.parametrize("tracked", [False, True])
def test_path_identity(
    mini: Path, monkeypatch: pytest.MonkeyPatch, name: str, tracked: bool
) -> None:
    file = "tests/" + name
    if tracked:
        put(file, CASES.replace("False", "True"))
        snapshot()
    put(file, CASES)
    change_peer()
    # Exercise both Git/filesystem spellings on either a composing or decomposing FS.
    actual = next(p.as_posix() for p in Path("tests").iterdir() if normalize("NFC", str(p)) == file)
    alt = normalize("NFD" if actual == file else "NFC", actual)
    assert "::" in actual or alt != actual

    def alternate(root: Path, ref: str) -> Diff:
        delta = inspect_diff(root, ref)
        delta.paths = [
            ("backend/" + alt) if normalize("NFC", p) == "backend/" + file else p
            for p in delta.paths
        ]
        return delta

    monkeypatch.setattr(command, "inspect_diff", alternate)
    expected = [actual + "::test_case[" + label + "]" for label in ("first::1", "last")]
    report = probe(1)
    assert report["mode"] == "subset" and sorted(pending()) == sorted(expected)
    assert report["executed"] == report["selected"] == 3
    for n in expected:
        assert report["priority"][n] == 0
        assert report["outcomes"][n] == "failed" and report["selected_ids"].count(n) == 1


@pytest.mark.parametrize("broken", ["base", "current", "both"])
def test_independent_syntax_errors(
    mini: Path, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(mini / "backend/src"))
    put("src/bwd/__init__.py", "")
    main = API + "main.py"
    api = "tests/contracts/test_api_errors.py"
    definition = "def message(): return 'ok'\n"
    put("../" + main, definition)
    put(
        api,
        """import pytest
from pathlib import Path
@pytest.mark.parametrize('variant', [1, 2])
def test_error(variant):
    assert "'ok'" in Path("src/bwd/apps/api/main.py").read_text()
""",
    )
    put("tests/test_use.py", "from bwd.core import one\ndef test_import(): assert one() == 1")
    bad = "../scripts/broken.py"
    if broken != "current":
        put(bad, "def invalid(:")
        git("add", bad)
    snapshot()
    put(bad, "def invalid2(:" if broken != "base" else "pass")
    put("../" + main, definition.replace("ok", "incorrect"))
    put("../" + CORE, START.replace("1", "5"))
    result = probe(1, rules={(main, "GET /healthz"): (api,)})
    assert result["mode"] == "subset" and not result["fallback"]
    for revision in ["base", "current"] if broken == "both" else [broken]:
        assert any(
            revision in cause and "scripts/broken.py" in cause and "SyntaxError" in cause
            for cause in result["warnings"]
        )
    for i in (1, 2):
        n = f"{api}::test_error[{i}]"
        assert result["priority"][n] == 1 and result["outcomes"][n] == "failed"
    assert result["outcomes"]["tests/test_use.py::test_import"] == "failed"


RETRY = "tests/test_retry.py"
FIRST = RETRY + "::test_first"
SCRIPT = """import atexit, json, os, pathlib

def test_first(pytestconfig):
    path = pathlib.Path(pytestconfig.getoption('basetemp')).parent / 'report.json'
    mode = os.getenv('DAMAGE')
    def corrupt():
        data = json.loads(path.read_text())
        if mode == "cleanup":
            data['cleanup'] = 'incomplete'
        elif mode == "duration":
            data['phases'][1][3] = -1
        else:
            data['phases'] = [row for row in data['phases'] if row[1] != mode]
        path.write_text(json.dumps(data))
    if mode:
        atexit.register(corrupt)
    else:
        assert not os.getenv('FAIL_FIRST')

def test_second():
    if os.getenv("CRASH"): os._exit(23)
"""


@pytest.mark.parametrize("damage", ["call", "setup", "teardown", "duration", "cleanup"])
def test_invalid_success_cannot_resolve(
    mini: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    put(RETRY, SCRIPT)
    snapshot()
    put(RETRY, SCRIPT + "# edit")
    monkeypatch.setenv("FAIL_FIRST", "1")
    assert probe(1)["outcomes"][FIRST] == "failed"
    put(RETRY, SCRIPT)
    change_peer()
    monkeypatch.setenv("DAMAGE", damage)
    result = probe(1)
    assert result["outcomes"].get(FIRST) != "passed"
    assert not result["resolved"] and pending() == [FIRST]
    monkeypatch.delenv("DAMAGE")
    again = probe(1)
    assert again["priority"][FIRST] == 0 and again["outcomes"][FIRST] == "failed"
    monkeypatch.delenv("FAIL_FIRST")
    assert probe()["resolved"] == [FIRST]


def test_crash_keeps_same_worker_failure(mini: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put(RETRY, SCRIPT)
    snapshot()
    put(RETRY, SCRIPT + "# trigger")
    monkeypatch.setenv("FAIL_FIRST", "1")
    monkeypatch.setenv("CRASH", "1")
    result = probe(1)
    assert "23" in result["error"]
    (worker,) = STATE.parent.glob("run-*/w*")
    assert not (worker / "report.json").exists()
    assert result["outcomes"].get(FIRST) == "failed" and pending() == [FIRST]
    assert result["executed"] == 2 and result["outcomes"][RETRY + "::test_second"] == "incomplete"
    put(RETRY, SCRIPT)
    change_peer()
    # Even with CRASH still enabled, only the first node needs a retry in this file.
    retry = probe(1)
    assert retry["retested"] == [FIRST] and retry["priority"][FIRST] == 0
    assert retry["outcomes"][FIRST] == "failed"
    monkeypatch.delenv("FAIL_FIRST")
    assert probe()["resolved"] == [FIRST]


def test_crash_never_resolves_a_successful_peer(
    mini: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    peer = SECOND + "::test_secondary"
    put(RETRY, SCRIPT)
    snapshot()
    put(SECOND, "def test_secondary(): assert False")
    assert probe(1)["pending"] == [peer]
    change_peer()
    put(RETRY, SCRIPT + "# trigger")
    monkeypatch.setenv("CRASH", "1")
    result = probe(1)
    assert result["outcomes"][peer] == "passed"
    assert result["resolved"] == [] and pending() == [peer]
    put(RETRY, SCRIPT)
    assert probe()["resolved"] == [peer]


def test_real_git_combined_spelling(mini: Path) -> None:
    file = "tests/test_é::value.py"
    put(file, CASES)
    data = probe(1)
    assert data["priorities"]["P0"] == data["executed"] == 2
    assert set(pending()) == set(data["selected_ids"])
    assert all(normalize("NFC", n).startswith(file + "::test_case[") for n in pending())
