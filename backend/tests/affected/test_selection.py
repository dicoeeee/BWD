"""Exercise real Git diffs in disposable repositories, never the caller's index."""

import subprocess
from pathlib import Path

import pytest

from .changes import inspect_diff
from .selection import Selection, select

SRC = "backend/src/bwd/"
CORE = SRC + "core.py"
TESTS = "backend/tests/"
DIRECT = "tests/test_direct.py::test_one"
OTHER = "tests/test_other.py::test_two"
CHAIN = "tests/test_chain.py::test_three"
UNRELATED = "tests/test_unrelated.py::test_four"
IDS = [DIRECT, OTHER, CHAIN, UNRELATED]
START = "def one(): return 1\ndef two(): return 2\n"


def put(path: str, text: str) -> None:
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text)


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def snapshot() -> None:
    git("add", ".")
    git("-c", "user.name=Fixture", "-c", "user.email=test@example.org", "commit", "-qm", "test")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    git("init", "-q")
    put(".gitignore", ".local_runtime/\n__pycache__/\n")
    put(CORE, START)
    put(SRC + "facade.py", "from .core import one as exported\n")
    put(SRC + "bridge.py", "from .facade import exported as api\nfrom . import loop\n")
    put(SRC + "loop.py", "from .bridge import api\ndef invoke(): return api()\n")
    put(TESTS + "test_direct.py", "import bwd.core as c\ndef test_one(): assert c.one()\n")
    put(TESTS + "test_other.py", "from bwd.core import two\ndef test_two(): assert two()\n")
    put(TESTS + "test_chain.py", "from bwd.loop import invoke\ndef test_three(): invoke()\n")
    put(TESTS + "test_unrelated.py", "def test_four(): pass\n")
    snapshot()
    return tmp_path


def pick(repo: Path, ids: list[str] = IDS) -> Selection:
    return select(inspect_diff(repo), ids, {})


def test_branch_index_worktree_and_new_cases(repo: Path) -> None:
    base = git("rev-parse", "HEAD")
    put(CORE, START.replace("1", "0"))
    snapshot()
    assert not inspect_diff(repo).paths
    assert select(inspect_diff(repo, base), IDS, {}).ids == [DIRECT, CHAIN]
    put("docs/staged only.md", "staged")
    git("add", "docs")
    put(TESTS + "test_other.py", "# local\n")
    put(TESTS + "test_new case.py", "def test_p(): pass")
    put(".local_runtime/ignored.py", "!")
    status = git("status", "--porcelain=v1", "-uall")
    delta = inspect_diff(repo, base)
    assert delta.baseline == base
    assert set(delta.paths) == {
        CORE,
        "docs/staged only.md",
        TESTS + "test_other.py",
        TESTS + "test_new case.py",
    }
    extra = [f"tests/test_new case.py::test_p[{key}]" for key in ("a :: b[*", "空 格")]
    result = select(delta, IDS + extra, {})
    assert result.ids == [DIRECT, OTHER, CHAIN, *extra]
    assert all(result.reasons[n] for n in result.ids)
    assert git("status", "--porcelain=v1", "-uall") == status


def test_direct_alias_reexport_transitive_cycle_and_reasons(repo: Path) -> None:
    put(CORE, START.replace("1", "10"))
    put(TESTS + "test_direct.py", Path(TESTS + "test_direct.py").read_text() + "# local")
    result = pick(repo)
    assert not result.fallback and result.ids == [DIRECT, CHAIN]
    assert result.changed_symbols[CORE] == ["one"]
    assert len(result.reasons[DIRECT]) >= 2
    assert any("bwd.facade" in why and "bwd.loop" in why for why in result.reasons[CHAIN])


@pytest.mark.parametrize("edit", ["rename", "delete", "add", "method", "move"])
def test_two_revisions(repo: Path, edit: str) -> None:
    if edit == "method":
        put(CORE, START.replace("def one(): return 1", "class one:\n    def read(self): return 1"))
        snapshot()
        put(CORE, Path(CORE).read_text().replace("return 1", "return 0"))
    elif edit == "move":
        git("mv", CORE, SRC + "new name.py")
        assert set(inspect_diff(repo).paths) == {CORE, SRC + "new name.py"}
    else:
        put(
            CORE,
            {
                "rename": START.replace("one", "first"),
                "delete": START.split("\n", 1)[1],
                "add": START + "def fresh(): pass\n",
            }[edit],
        )
    result = pick(repo)
    assert {DIRECT, CHAIN} <= set(result.ids) and not result.fallback
    if edit == "add":
        assert OTHER in result.ids
    if edit == "method":
        assert result.changed_symbols[CORE] == ["one"]
    if edit == "rename":
        assert set(result.changed_symbols[CORE]) == {"first", "one"}


@pytest.mark.parametrize(
    "edited",
    [
        "flag = 123\n" + START,
        "@wrap\n" + START,
        "class one(metaclass=Meta): pass\ndef two(): pass",
        "from external import *\n" + START,
        START.replace("1", "getattr(obj, name)()"),
        START.replace("1", "handlers[key]()"),
        START.replace("1", "globals()['run']()"),
        START + "one = replacement\n",
        START.replace("1", "exec(code)"),
    ],
)
def test_module_wide_for_ambiguous_changes(repo: Path, edited: str) -> None:
    put(CORE, edited)
    assert set(IDS[:-1]) <= set(pick(repo).ids)


@pytest.mark.parametrize(
    "binding",
    [
        "from bwd.core import *",
        "import bwd.core as c\ngetattr(c, key)()",
        "import bwd.core as c\ndispatch(c)",
        "from bwd.core import one as api\nfrom somewhere import other as api",
        "from bwd.core import one as api\napi = other",
        "import bwd.core as c\nother = c",
    ],
)
def test_ambiguous_binding_propagates_to_all_downstream(repo: Path, binding: str) -> None:
    put(SRC + "facade.py", binding + "\ndef sibling(): pass\n")
    put(TESTS + "test_chain.py", "from bwd.facade import sibling\n")
    snapshot()
    put(CORE, START.replace("1", "0"))
    assert CHAIN in pick(repo).ids


def test_nested_conftest_and_shared_helpers(repo: Path) -> None:
    put(TESTS + "shared.py", "def thing(): pass\n")
    put(TESTS + "area/conftest.py", "from shared import thing\n")
    put(TESTS + "test_direct.py", "from shared import thing\n")
    put(TESTS + "area/more/test_use.py", "def test_it(thing): pass\n")
    snapshot()
    use = "tests/area/more/test_use.py::test_it"
    put(TESTS + "shared.py", "def thing(): return 2\n")
    assert pick(repo, IDS + [use]).ids == [DIRECT, use]
    snapshot()
    put(TESTS + "area/conftest.py", "def thing(): pass\n")
    assert pick(repo, IDS + [use]).ids == [use]


@pytest.mark.parametrize(
    "path",
    [
        "contracts/db/schema.sql",
        "backend/alembic/versions/new.py",
        SRC + "kernel/models/a.py",
        SRC + "kernel/settings.py",
        TESTS + "conftest.py",
        TESTS + "run_parallel.py",
        TESTS + "affected/rules.py",
        "fixtures/skill/README.md",
        "unknown",
    ],
)
def test_mixed_full_precedes_subset(repo: Path, path: str) -> None:
    put(path, "# change")
    put(TESTS + "test_direct.py", "def test_one(): pass")
    result = pick(repo)
    if path in ("unknown", "fixtures/skill/README.md"):
        assert not result.fallback and path in str(result.warnings)
        assert result.ids == [DIRECT]
    else:
        assert result.ids == IDS and any(path in cause for cause in result.fallback)


@pytest.mark.parametrize("kind", ["parse", "empty", "deleted", "dynamic"])
def test_unknown_or_empty_never_succeeds_silently(repo: Path, kind: str) -> None:
    orphan = SRC + "orphan.py"
    if kind == "deleted":
        put(orphan, "pass")
        snapshot()
        Path(orphan).unlink()
    elif kind == "dynamic":
        put(SRC + "bridge.py", "import importlib\nmod = importlib.import_module(key)")
        snapshot()
        put(CORE, START.replace("1", "3"))
    else:
        put(orphan, "def (:" if kind == "parse" else "def not_called(): pass")
    result = pick(repo)
    assert result.warnings and not result.fallback


def test_module_reexport_also_used_locally(repo: Path) -> None:
    put(SRC + "facade.py", "import bwd.core as api\ndef local(): return api.two()\n")
    put(TESTS + "test_chain.py", "from bwd.facade import api\ndef test_three(): api.one()\n")
    snapshot()
    put(CORE, START.replace("1", "4"))
    assert CHAIN in pick(repo).ids


def test_dynamic_import_alias(repo: Path) -> None:
    put(CORE, "from importlib import import_module as load\n" + START)
    snapshot()
    put(CORE, Path(CORE).read_text().replace("return 1", "return load(key).run()"))
    plan = pick(repo)
    assert {DIRECT, OTHER, CHAIN} <= set(plan.ids)
    assert "dynamic import" in str(plan.warnings) and not plan.fallback


def test_merge_base_of_divergent_branches(repo: Path) -> None:
    base = git("rev-parse", "HEAD")
    git("checkout", "-qb", "base-branch")
    put("branch-only", "must not be part of the diff")
    snapshot()
    git("checkout", "-qb", "topic-branch", base)
    put(CORE, START.replace("1", "4"))
    snapshot()
    diff = inspect_diff(repo, "base-branch")
    assert diff.baseline == base and diff.paths == [CORE]


def test_new_registered_graph_consumer_discovered(repo: Path) -> None:
    from .rules import API, GRAPH

    route = API + "kb_tools.py"
    put(
        route,
        "from bwd.core import one\ndef tools_router():\n"
        "    @router.post('/tools/graph')\n    def graph(): return one()\n",
    )
    put(API + "kb.py", "from .kb_tools import tools_router\n")
    put(API + "main.py", "from .kb import tools_router\n")
    put(
        TESTS + "test_unrelated.py",
        "from bwd.apps.api.main import create_app\nURL = '/api/v1/kb/tools/graph'\n",
    )
    snapshot()
    put(CORE, START.replace("1", "3"))
    result = select(inspect_diff(repo), IDS, {(route, GRAPH): ("tests/test_chain.py",)})
    assert UNRELATED in result.ids and OTHER not in result.ids


def test_reflection_in_owner_outside_edit_cannot_hide_local_callers(repo: Path) -> None:
    code = START.replace("return 2", "return globals()[key]()")
    put(CORE, code)
    snapshot()
    put(CORE, code.replace("1", "4"))
    assert OTHER in pick(repo).ids
