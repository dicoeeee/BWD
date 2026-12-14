"""Run a current affected inventory through the existing supervisor, without publication."""

import json
import sys
import tempfile
from pathlib import Path
from time import monotonic
from typing import Any

from run_parallel import Supervisor, configure

from .changes import inspect_diff
from .rules import RULES, Rules
from .selection import Selection, select


def outcomes(root: Path, data: dict[str, Any]) -> None:
    # Preserve partial results even if 11d rejects the session or a peer crashes.
    results = {}
    for report in sorted(root.glob("w*/report.json")):
        try:
            for node, phase, outcome, _, reason in json.loads(report.read_bytes())["phases"]:
                if phase == "setup":
                    data["executed"] += 1
                    results[node] = "incomplete"
                if outcome == "failed":
                    results[node] = "failed"
                elif outcome == "skipped":
                    results[node] = "skipped"
                    data["skip_reasons"][node] = reason
                elif phase == "teardown" and results.get(node) == "incomplete":
                    results[node] = "passed"
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            continue  # malformed evidence already fails the authoritative reconciliation
    data["outcomes"] = results


def run(ref: str = "", rules: Rules = RULES, *, cli: bool = False) -> int:
    start = monotonic()
    repo = Path.cwd().parent
    base = repo / ".local_runtime/affected"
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
        outcomes={},
        skip_reasons={},
    )
    try:
        workers = configure(supervisor) if cli else 2
        try:
            diff = inspect_diff(repo, ref)
        except (OSError, ValueError) as exc:
            data["fallback"] = [f"ANALYSIS_FAILED {exc}"]
            diff = None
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
        mode = "full" if selection.fallback else "subset"
        data.update(
            mode=mode,
            selected_ids=selection.ids,
            total=len(inventory),
            selected=len(selection.ids),
            unselected=len(inventory) - len(selection.ids),
            reasons=selection.reasons,
            chains=selection.chains,
            changed_symbols=selection.changed_symbols,
            fallback=selection.fallback,
        )
        for i, cause in enumerate(selection.fallback):
            if i < 5 or cause.startswith(("INVALID_MAPPING_TARGET", "UNMAPPED_ENTRYPOINT")):
                print(f"FULL_FALLBACK {cause}", flush=True)
        if len(selection.fallback) > 5:
            print(f"{len(selection.fallback)} fallback causes in report")
        print(f"test-affected {mode} selected={len(selection.ids)}/{len(inventory)}", flush=True)
        supervisor.run_inventory(root, workers, inventory, selection.ids)
        data["status"] = "PASSED"
        return 0
    except Exception as exc:
        data["error"] = f"{type(exc).__name__}: {exc}"
        print(f"test-affected failed: {exc}", file=sys.stderr)
        return 128 + supervisor.interrupt if supervisor.interrupt else 1
    finally:
        outcomes(root, data)
        data["wall_seconds"] = monotonic() - start
        report.write_text(json.dumps(data, indent=2) + "\n")
        print(f"{data['status']} wall={data['wall_seconds']:.2f}s", flush=True)
