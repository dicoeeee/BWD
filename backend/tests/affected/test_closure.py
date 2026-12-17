"""Closure regressions use live Git diffs, collection and worker outcomes."""

import json
from pathlib import Path

import pytest

from .rules import CONTRACTS, DOMAINS, OWNERS, Rules
from .test_feedback import HISTORY, SECOND, SECONDARY, SMOKE, probe
from .test_feedback import mini as mini
from .test_round1 import CASES, pending
from .test_selection import git, put, snapshot

MODULE = DOMAINS + "collector/_internal/example.py"
OWNER = "tests/test_example.py::test_owner"
OLD = "tests/contracts/test_storage.py"
LIVE = "tests/contracts/test_live.py"
DI = "DI example"


def test_closure_case_rename(mini: Path) -> None:
    # With core.ignorecase the working file may retain the index spelling in git diff.
    new = "tests/test_Secondary.py"
    Path(SECOND).rename(new)
    put(new, CASES)
    expected = [new + "::test_case[" + label + "]" for label in ("first::1", "last")]
    put(str(HISTORY), json.dumps(dict.fromkeys(expected, 100)))
    report = probe(1)
    assert report["mode"] == "subset" and report["over_budget"]
    # On a case-sensitive volume the old file is actually gone. Git cannot pair
    # that deletion with an untracked replacement, so core smoke is mandatory.
    deleted = not Path(SECOND).exists()
    assert report["warnings"] == ([f"UNRESOLVED_DELETION backend/{SECOND}"] if deleted else [])
    selected = [SMOKE, *expected] if deleted else expected
    assert report["selected_ids"] == selected and report["executed"] == len(selected)
    outcomes = dict.fromkeys(expected, "failed")
    if deleted:
        assert report["priority"][SMOKE] == 1
        assert report["reasons"][SMOKE] == ["CORE_SMOKE"]
        outcomes[SMOKE] = "passed"
    assert report["outcomes"] == outcomes
    assert all(report["priority"][n] == 0 for n in expected)
    assert sorted(pending()) == sorted(expected)


def test_closure_distinct_spellings(mini: Path) -> None:
    from .changes import inspect_diff
    from .selection import select

    put(SECOND, "def test_secondary(): pass  # changed")
    peer = "tests/test_Secondary.py::test_secondary"
    # Exact spellings must stay distinct even on hosts unable to create both names.
    plan = select(inspect_diff(mini), [SECONDARY, peer], {})
    assert plan.priority == {SECONDARY: 0}


def setup_domain() -> None:
    put("../" + MODULE, "value = 1")
    put("tests/test_example.py", "def test_owner(): pass")
    put(LIVE, CASES.replace("False", "True"))
    snapshot()
    put("../" + MODULE, "value = 2")


@pytest.mark.parametrize("origin", ["RULES", "OWNERS", "CONTRACTS"])
@pytest.mark.parametrize("partial", [False, True])
def test_closure_each_target(
    mini: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    origin: str,
    partial: bool,
) -> None:
    setup_domain()
    put(SECOND, "def test_secondary(): pass  # change")
    names = ("live", "storage", "gone") if partial else ("storage",)
    targets = tuple(f"tests/contracts/test_{name}.py" for name in names)
    if origin == "CONTRACTS":
        monkeypatch.setitem(CONTRACTS, "collector", names)
    else:
        monkeypatch.delitem(CONTRACTS, "collector")
    rules: Rules = {}
    if origin == "RULES":
        rules[MODULE, DI] = targets
    if origin == "OWNERS":
        monkeypatch.setitem(OWNERS, MODULE, targets)
    report = probe(rules=rules)
    console = capsys.readouterr().out
    print(console)
    invalid = [w for w in report["warnings"] if w.startswith("INVALID_MAPPING_TARGET")]
    missing = set(targets) - {LIVE}
    assert len(invalid) == len(missing)
    for target in missing:
        (warning,) = [w for w in invalid if target in w]
        assert origin in warning and ("collector" if origin == "CONTRACTS" else MODULE) in warning
        assert "WARNING " + warning in console
    assert report["mode"] == "subset" and not report["fallback"]
    assert report["selected"] < report["total"]
    assert {SECONDARY, OWNER, SMOKE} <= report["outcomes"].keys()
    assert report["priority"][SECONDARY] == 0
    assert report["priority"][OWNER] == report["priority"][SMOKE] == 1
    if partial:
        for variant in ("first::1", "last"):
            node = LIVE + "::test_case[" + variant + "]"
            assert report["priority"][node] == 1 and report["outcomes"][node] == "passed"
            assert any(
                {"RULES": DI, "OWNERS": "MODULE ", "CONTRACTS": "CONTRACT "}[origin] in why
                for why in report["reasons"][node]
            )


@pytest.mark.parametrize("move", [False, True])
def test_closure_real_contract_removed(mini: Path, move: bool) -> None:
    put(OLD, "def test_storage(): pass")
    for name in ("ba", "code_host"):
        put(f"tests/contracts/test_{name}.py", "def test_ok(): pass")
    setup_domain()
    new = "tests/contracts/test_moved.py"
    if move:
        git("mv", OLD, new)
    else:
        Path(OLD).unlink()
    report = probe()
    assert any("CONTRACTS" in w and OLD in w for w in report["warnings"])
    assert report["mode"] == "subset" and not report["fallback"]
    for name in ("ba", "code_host"):
        node = f"tests/contracts/test_{name}.py::test_ok"
        assert report["priority"][node] == 1 and report["outcomes"][node] == "passed"
    if move:
        assert report["priority"][new + "::test_storage"] == 0


def test_closure_overlap_and_global(
    mini: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    setup_domain()
    monkeypatch.setitem(OWNERS, MODULE, (LIVE, OLD))
    monkeypatch.setitem(CONTRACTS, "collector", ("live", "storage"))
    put(LIVE, CASES.replace("False", "True") + "# modified")
    put("tests/conftest.py", "# shared")
    report = probe(rules={(MODULE, DI): (LIVE + "::test_case", OLD)})
    console = capsys.readouterr().out
    print(console)
    assert report["mode"] == "full" and report["selected"] == report["total"]
    assert report["fallback"] == ["GLOBAL_CHANGE backend/tests/conftest.py"]
    assert "FULL_FALLBACK " + report["fallback"][0] in console
    for origin in ("RULES", "OWNERS", "CONTRACTS"):
        assert any(
            origin in w and OLD in w and "WARNING " + w in console for w in report["warnings"]
        )
    for variant in ("first::1", "last"):
        node = LIVE + "::test_case[" + variant + "]"
        assert report["priority"][node] == 0 and report["selected_ids"].count(node) == 1
        assert {
            f"CHANGED backend/{LIVE}",
            f"MODULE {MODULE} -> {LIVE}",
            f"CONTRACT {MODULE}",
            f"CONTRACT {MODULE} {DI}",
        } <= set(report["reasons"][node])


def test_closure_invalid_without_candidates(mini: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    Path("tests/contracts/test_health.py").unlink()
    snapshot()
    put("../" + MODULE, "value = 2")
    monkeypatch.setitem(CONTRACTS, "collector", ("storage",))
    report = probe(1)
    assert any("CONTRACTS" in w and OLD in w for w in report["warnings"])
    assert not report["fallback"] and report["executed"] == 0
    assert "NO_RUNNABLE_CANDIDATES" in report["error"]
