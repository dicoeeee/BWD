"""Price candidate sets with 11d's scheduler. Nothing here controls execution."""

from pathlib import Path
from typing import Any

from parallel_runner.schedule import INITIAL, SEEDS, plan, read_weights, unit

from .selection import Selection

BUDGET = 90
STARTUP = 12  # collection, AST analysis and simultaneous worker startup
MARGIN = 2  # allow for cold fixtures and contention relative to full-run measurements


def history(path: Path) -> tuple[dict[str, float], str]:
    weights = read_weights(path)
    return weights, "loaded" if weights else "invalid" if path.exists() else "missing"


def choose(
    selection: Selection, inventory: list[str], weights: dict[str, float], workers: int
) -> dict[str, Any]:
    priority = selection.priority
    costs = {n: weights.get(n, SEEDS.get(unit(n), INITIAL.get(unit(n), 0.15))) for n in priority}

    def estimate(nodes: list[str]) -> tuple[float, list[float]]:
        batches = plan(nodes, weights, workers) if nodes else []
        loads = [sum(costs[n] for n in batch) for batch in batches]
        return STARTUP + MARGIN * max(loads, default=0.0), loads

    required = [n for n in inventory if n in priority and priority[n] < 2]
    selected = required.copy()
    mandatory, _ = estimate(required)
    if selection.fallback:
        selected = inventory.copy()
    elif mandatory <= BUDGET:
        optional = [n for n in inventory if priority.get(n) in (2, 3)]
        for node in sorted(optional, key=lambda n: (priority[n], costs[n], n)):
            if estimate([*selected, node])[0] <= BUDGET:
                selected.append(node)
    members = set(selected)
    ids = [n for n in inventory if n in members]
    seconds, loads = estimate(ids)
    counts = {f"P{i}": sum(priority[n] == i for n in ids) for i in range(4)}
    return {
        "budget_seconds": BUDGET,
        "startup_seconds": STARTUP,
        "safety_factor": MARGIN,
        "estimated_seconds": seconds,
        "mandatory_seconds": mandatory,
        "worker_seconds": loads,
        "worker_limit": workers,
        "over_budget": (
            "P0/P1 mandatory"
            if mandatory > BUDGET
            else "FULL_FALLBACK"
            if seconds > BUDGET
            else None
        ),
        "priorities": counts,
        "selected_ids": ids,
        "selected": len(ids),
        "unselected": len(inventory) - len(ids),
        "omitted": {
            "budget": len(priority) - len(ids),
            "unrelated": len(inventory) - len(priority),
        },
        "omitted_ids": [n for n in inventory if n in priority and n not in members],
        "default_estimates": sum(n not in weights for n in ids),
    }
