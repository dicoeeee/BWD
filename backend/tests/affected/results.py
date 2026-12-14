"""Cross-check worker evidence and recover observed failures after a process exit."""

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from parallel_runner.protocol import LIVE, REASON, exact

type Row = list[Any]


def read_journal(worker: Path, assigned: set[str], rows: list[Row]) -> None:
    """Only read a contiguous prefix. A crash may leave a torn final line."""
    with (worker / "phases.jsonl").open("rb") as stream:
        for line in stream:
            row = json.loads(line)
            if not isinstance(row, list) or len(row) != 5:
                raise ValueError("invalid phase journal entry")
            node, when, outcome, duration, reason = row
            if (
                node not in assigned
                or when not in ("setup", "call", "teardown")
                or outcome not in ("passed", "failed", "skipped")
                or type(duration) not in (int, float)
                or not math.isfinite(duration)
                or duration < 0
                or not isinstance(reason, str)
                or (outcome != "skipped" and reason)
            ):
                raise ValueError("invalid phase journal entry")
            rows.append(row)


def verified(worker: Path, inventory: list[str], assigned: list[str], rows: list[Row]) -> None:
    """A regular assertion failure is a complete run, unlike a corrupt or crashed one."""
    report = json.loads((worker / "report.json").read_bytes())
    process = json.loads((worker / "process.json").read_bytes())
    code = int(any(row[2] == "failed" for row in rows))
    members = set(assigned)
    expected = [node for node in inventory if node in members]
    exact(assigned, expected, "worker inventory")
    exact(inventory, report["discovered"], "worker discovery")
    if (
        report["assigned"] != assigned
        or report["selected"] != expected
        or not report["pytest_args"]
        or report["errors"] != []
        or report["warnings"] != []
        or report["cleanup"] != "verified"
        or report["cancelled"] is not False
        or report["in_call"] is not False
        or process["error"]
        or process["exit"] != code
        or report["exit"] != code
        or report["phases"] != rows
        or report["skips"] != [r[0] for r in rows if r[2] == "skipped"]
    ):
        raise ValueError("inconsistent worker report, journal or process status")
    phases = []
    for node, when, outcome, _, reason in rows:
        if outcome == "skipped" and (node, when, reason) != (LIVE, "setup", REASON):
            raise ValueError(f"unexpected skip {node}")
        phases.append((node, when))
    calls = {n for n, when, status, _, _ in rows if when == "setup" and status == "passed"}
    if phases != [
        (n, phase)
        for n in expected
        for phase in ("setup", "call", "teardown")
        if phase != "call" or n in calls
    ]:
        raise ValueError("incomplete or out-of-order worker phases")


def outcomes(root: Path, data: dict[str, Any], inventory: list[str]) -> bool:
    """Return True if any session is incomplete. Never infer success from a journal alone."""
    selected = set(data["selected_ids"])
    results: dict[str, str] = {}
    problems: list[str] = []
    assigned_all: list[str] = []
    for worker in sorted(root.glob("w*")):
        rows: list[Row] = []
        trusted = False
        try:
            assigned = json.loads((worker / "assigned.json").read_bytes())
            if not isinstance(assigned, list) or not set(assigned) <= selected:
                raise ValueError("unknown assignment")
            assigned_all.extend(assigned)
            read_journal(worker, set(assigned), rows)
            verified(worker, inventory, assigned, rows)
            trusted = True
        except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
            problems.append(f"{worker.name}: {exc}")
        phases: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for node, when, outcome, _, reason in rows:
            phases[node].append((when, outcome))
            if when == "setup":
                data["executed"] += 1
            if outcome == "skipped":
                data["skip_reasons"][node] = reason
        for node, events in phases.items():
            if results.get(node) == "failed" or any(s == "failed" for _, s in events):
                results[node] = "failed"
            elif any(s == "skipped" for _, s in events):
                results[node] = "skipped"
            elif trusted and events == [
                ("setup", "passed"),
                ("call", "passed"),
                ("teardown", "passed"),
            ]:
                results[node] = "passed"
            else:
                results[node] = "incomplete"
    if Counter(assigned_all) != Counter(data["selected_ids"]) or set(results) != selected:
        problems.append("incomplete assignment or execution")
    data.update(outcomes=results, evidence_errors=problems)
    return bool(problems)
