"""Mini offline fixture. Run in the BWD Python environment. Never starts a live agent."""

import argparse
import hashlib
import json
from pathlib import Path

from bwd.kernel.digests import compute_tree_digest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("catalog", "check", "regression"))
    parser.add_argument("--suite", choices=("isolation",))
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--mode", choices=("normal", "drift", "catalog_error", "check_fail"), default="normal"
    )
    args = parser.parse_args()
    cases = json.loads((HERE / "cases.json").read_bytes())
    if args.command == "catalog":
        if args.mode == "catalog_error":
            parser.error("catalog input unavailable")
        ids = [case["id"] for case in cases]
        if len(ids) != len(set(ids)):
            parser.error("duplicate case ID")
        for item in json.loads((HERE / "behaviors.json").read_bytes()):
            source = REPO / item["source"]
            actual = hashlib.sha256(source.read_bytes()).hexdigest()
            if args.mode == "drift" or actual != item["sha256"]:
                parser.error(f"requirement sources changed: {item['source']}")
        result = {"cases": len(cases)}
    elif args.command == "check":
        if args.mode == "check_fail":
            parser.error("fixture test failed")
        skipped = [case["id"] for case in cases if case.get("skip") is True]
        result = {"passed": len(cases) - len(skipped), "failed": 0, "skipped": len(skipped),
                  "skipped_ids": skipped}
        if args.suite == "isolation":
            if args.output is None or args.output.exists():
                parser.error("isolation requires a new output directory")
            args.output.mkdir(parents=True)
            result["live_agent"] = "not_run"
            (args.output / "result.json").write_text(json.dumps(result))
    else:
        if not args.source or not (args.source / "result.json").is_file():
            parser.error("missing sealed regression evidence")
        evidence = json.loads((args.source / "result.json").read_bytes())
        if evidence["case_id"] != cases[0]["id"] or evidence["expected"] != evidence["observed"]:
            parser.error("regression mismatch")
        result = {"skill_sha256": compute_tree_digest(REPO / "skills/ci-self-healing")}
    print(json.dumps(result))


if __name__ == "__main__":
    main()
