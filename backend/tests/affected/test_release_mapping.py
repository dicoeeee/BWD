"""The registered routes must match actual FastAPI decorators and keep the ANTI guard."""

import ast
from pathlib import Path

from .entries import entries
from .rules import (
    ADMISSION,
    ANTI,
    ANTI_04,
    API,
    APPS,
    CONTRACTS,
    DOMAINS,
    OWNERS,
    PLATFORM,
    RECOVERY,
    RULES,
    SCOPE,
)
from .selection import critical


def test_registered_release_consumers() -> None:
    path = API + "releases.py"
    routes = set(entries(path, ast.parse(Path(path.removeprefix("backend/")).read_text())))
    assert len(routes) == 9
    assert routes == {name for file, name in RULES if file == path}
    for name in routes:
        targets = RULES[path, name]
        assert {ANTI_04, PLATFORM, RECOVERY, ADMISSION, SCOPE} <= set(targets)
        assert "tests/collector/test_entries.py" not in targets
    assert ANTI_04 in ANTI and "platform_a" in CONTRACTS["release"]
    for edge in [("bootstrap.py", "DI build_releases"), ("release_hooks.py", "DI S8b completion")]:
        assert {ANTI_04, ADMISSION, SCOPE} <= set(RULES[APPS + edge[0], edge[1]])
    assert SCOPE in OWNERS[DOMAINS + "release/_internal/visibility.py"]
    assert ADMISSION in OWNERS[DOMAINS + "workbench/_internal/lifecycle.py"]
    variants = [ANTI_04 + "::test_fault_matrix[x]", PLATFORM + "::test_query"]
    assert critical([*variants, RECOVERY + "::test_resume"]) == variants
