"""Fail closed on collection drift, malformed evidence and partial test protocols."""

import json
import math
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

LIVE = "tests/contracts/test_agent_runtime.py::test_live_icode_zero_business_data"
REASON = "BWD_RUN_LIVE_ICODE_SMOKE=1"


def exact(expected: list[str], actual: list[str], label: str) -> None:
    want, got = Counter(expected), Counter(actual)
    if not want or want != got or len(want) != len(expected):
        duplicates = [k for k in want | got if max(want[k], got[k]) > 1]
        raise ValueError(
            f"{label}: missing {list((want - got).elements())[:5]}, "
            f"unexpected {list((got - want).elements())[:5]}, duplicate {duplicates[:5]}"
        )


def reconcile(ids: list[str], phases: Sequence[object]) -> dict[str, float]:
    """Validate actual phase boundaries, including a genuine skip with no call."""
    executed: list[str] = []
    durations: dict[str, float] = {}
    active = ""
    next_phase = "setup"
    for row in phases:
        if not isinstance(row, list) or len(row) != 5:
            raise ValueError(f"invalid phase {row!r}")
        node, when, outcome, duration, reason = row
        if not isinstance(node, str) or when != next_phase or (active and active != node):
            raise ValueError(f"{node}: expected {active} {next_phase}, got {when}")
        if type(duration) not in (float, int) or duration < 0 or not math.isfinite(duration):
            raise ValueError(f"invalid duration for {node} {when}")
        durations[node] = durations.get(node, 0.0) + duration
        if outcome == "skipped":
            if (node, when, reason) != (LIVE, "setup", REASON):
                raise ValueError(f"{node} {when}: unexpected skip {reason}")
        elif outcome != "passed" or reason != "":
            raise ValueError(f"{node} {when}: {outcome} {reason}")
        if when == "setup":
            active = node
            next_phase = "teardown" if outcome == "skipped" else "call"
        elif when == "call":
            next_phase = "teardown"
        else:
            executed.append(node)
            active, next_phase = "", "setup"
    if active:
        raise ValueError(f"incomplete {active}: missing {next_phase}")
    exact(ids, executed, "executed")
    return durations


def read_report(
    path: Path, inventory: list[str] | None = None, assigned: list[str] | None = None
) -> tuple[list[str], dict[str, float]]:
    data = json.loads(path.read_bytes())
    if data["errors"] != [] or data["warnings"] != [] or data["cleanup"] != "verified":
        raise ValueError(f"collection/cleanup: {data['errors']}, warnings: {data['warnings']}")
    if data["cancelled"] is not False or data["in_call"] is not False:
        raise ValueError("interrupted or unfinished session")
    if data["assigned"] != assigned or not data["pytest_args"]:
        raise ValueError("incomplete or mismatched worker command")
    discovered = data["discovered"]
    selected = data["selected"]
    if not all(
        isinstance(x, list) and all(isinstance(n, str) and n for n in x)
        for x in (discovered, selected, data["skips"])
    ):
        raise ValueError("malformed node list")
    exact(inventory if inventory is not None else discovered, discovered, "discovered")
    exact(assigned if assigned is not None else discovered, selected, "selected")
    if inventory is not None and assigned is not None:
        members = set(assigned)
        if selected != [node for node in inventory if node in members]:
            raise ValueError("worker departed from serial collection order")
    phases = data["phases"]
    if not isinstance(phases, list) or (assigned is None and phases):
        raise ValueError("bad phase list")
    durations = reconcile(selected, phases) if assigned is not None else {}
    if data["skips"] != [row[0] for row in phases if row[2] == "skipped"]:
        raise ValueError("inconsistent skips")
    if data["exit"] != 0:
        raise ValueError(f"pytest exit {data['exit']}")
    return selected, durations
