"""Run the budgeted inventory through the existing supervisor without publication."""

import json
import sys
import tempfile
from pathlib import Path
from time import monotonic
from typing import Any

from run_parallel import Supervisor, configure

from .budget import BUDGET, choose, history
from .changes import BaselineError, inspect_diff
from .failures import branch_key, load, record
from .results import outcomes
from .rules import RULES, Rules
from .selection import Selection, select


def run(ref: str = "", rules: Rules = RULES, *, cli: bool = False) -> int:
    start = monotonic()
    repo = Path.cwd().parent
    base = repo / ".local_runtime/affected"
    state = base / "last-failed.json"
    base.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=base, prefix="run-"))
    report = root / "report.json"
    print(f"test-affected report: {report}", flush=True)
    supervisor = Supervisor()
    data: dict[str, Any] = dict(
        status="FAILED",
        mode="none",
        base_ref=ref or "HEAD",
        baseline=None,
        changed_paths=[],
        excluded_paths=[],
        selected=0,
        unselected=0,
        executed=0,
        total=0,
        selected_ids=[],
        reasons={},
        changed_symbols={},
        chains=[],
        fallback=[],
        warnings=[],
        outcomes={},
        skip_reasons={},
        budget_seconds=BUDGET,
        estimated_seconds=0,
        priorities=dict.fromkeys(("P0", "P1", "P2", "P3"), 0),
        omitted={},
        branch_key=None,
        pending=[],
        retested=[],
        resolved=[],
        missing_failed=[],
    )
    try:
        workers = configure(supervisor) if cli else 2
        try:
            data["branch_key"] = branch_key(repo)
        except (OSError, ValueError) as exc:
            print(f"WARNING branch unavailable: {exc}")
        try:
            diff = inspect_diff(repo, ref)
        except BaselineError as exc:
            data["fallback"] = [f"GIT_BASELINE {exc}"]
            diff = None
        if data["branch_key"]:
            data["pending"] = load(state).get(data["branch_key"], [])
        if diff:
            data.update(
                baseline=diff.baseline, changed_paths=diff.paths, excluded_paths=diff.excluded
            )
            print(f"baseline={diff.baseline} changed={len(diff.paths)}", flush=True)
            if not diff.relevant:
                reason = "docs_only" if diff.paths else "clean"
                data.update(status="NO_APPLICABLE_CHANGES", reason=reason)
                print(f"NO_APPLICABLE_CHANGES reason={reason} selected=0 executed=0")
                return 0
        inventory, _ = supervisor.execute([(root / "collect", None)])
        if diff:
            selection = select(diff, inventory, rules)
        else:
            selection = Selection(fallback=data["fallback"])
            selection.finish(inventory)
        retry = sorted(set(data["pending"]).intersection(inventory))
        missing = sorted(set(data["pending"]).difference(inventory))
        selection.add(retry, "LAST_FAILED", 0)
        mode = "full" if selection.fallback else "subset"
        weights, source = history(base.parent / "parallel/times.json")
        data.update(
            mode=mode,
            total=len(inventory),
            history=source,
            history_entries=len(weights),
            reasons=selection.reasons,
            priority=selection.priority,
            chains=selection.chains,
            changed_symbols=selection.changed_symbols,
            fallback=selection.fallback,
            warnings=selection.warnings,
            retested=retry,
            missing_failed=missing,
        )
        data.update(choose(selection, inventory, weights, workers))
        for cause in selection.fallback:
            print(f"FULL_FALLBACK {cause}", flush=True)
        for cause in selection.warnings:
            print(f"WARNING {cause}", flush=True)
        if missing:
            print(f"missing failed IDs: {missing}")
        print(
            f"test-affected {mode} selected={data['selected']}/{len(inventory)} "
            f"{data['priorities']} history={source} estimate={data['estimated_seconds']:.2f}s "
            f"budget={BUDGET}s over={data['over_budget']} retry={len(retry)}",
            flush=True,
        )
        if not data["selected_ids"]:
            raise ValueError("NO_RUNNABLE_CANDIDATES for relevant changes")
        try:
            supervisor.run_inventory(root, workers, inventory, data["selected_ids"])
        finally:
            incomplete = outcomes(root, data, inventory)
            record(state, data, incomplete or bool(supervisor.interrupt))
        if incomplete:
            raise ValueError(str(data["evidence_errors"]))
        data["status"] = "PASSED"
        if mode == "subset":
            print("Subset only. Full acceptance still required: make test-parallel")
        return 0
    except Exception as exc:
        data["error"] = f"{type(exc).__name__}: {exc}"
        print(f"test-affected failed: {exc}", file=sys.stderr)
        return 128 + supervisor.interrupt if supervisor.interrupt else 1
    finally:
        data["wall_seconds"] = monotonic() - start
        report.write_text(json.dumps(data, indent=2) + "\n")
        print(f"{data['status']} wall={data['wall_seconds']:.2f}s", flush=True)
