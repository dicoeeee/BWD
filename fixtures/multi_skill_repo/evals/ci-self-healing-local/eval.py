"""Run the fixture's local entry under both capture modes in a clean workspace."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from bwd.kernel.digests import compute_tree_digest

HERE = Path(__file__).resolve().parent
SKILL = HERE.parents[1] / "skills/ci-self-healing-local"


def run_cases(cases):
    observations = {}
    with TemporaryDirectory() as workspace:
        capture = Path(workspace) / "capture.log"
        for case in cases:
            capture.write_text(case["log"], encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(SKILL / "entry.py"), case["entry"], str(capture)],
                cwd=workspace,
                env={},
                check=True,
                capture_output=True,
                text=True,
            )
            observed = json.loads(result.stdout)
            if observed != {"entry": case["entry"], "category": case["category"]}:
                raise ValueError(f"Unexpected diagnosis: {observed}")
            observations[observed["entry"]] = observed["category"]
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("catalog", "check", "regression"))
    parser.add_argument("--suite", choices=("isolation",))
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--mode", default="normal")
    args = parser.parse_args()
    if args.mode != "normal":
        parser.error("unsupported fixture mode")
    cases = json.loads((HERE / "cases.json").read_bytes())
    if args.command == "catalog":
        if sorted(case["entry"] for case in cases) != ["local_compile", "local_log_download"]:
            parser.error("catalog must include each local entry exactly once")
        result = {"cases": len(cases)}
    else:
        observations = run_cases(cases)
        result = {"passed": len(observations), "failed": 0, "skipped": 0, "entries": observations}
        if args.suite == "isolation":
            args.output.mkdir()
            result["live_agent"] = "not_run"
            (args.output / "result.json").write_text(json.dumps(result), encoding="utf-8")
        if args.command == "regression":
            if observations != json.loads((args.source / "result.json").read_bytes()):
                parser.error("sealed regression mismatch")
            result["skill_sha256"] = compute_tree_digest(SKILL)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
