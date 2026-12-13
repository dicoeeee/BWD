"""Classify a toolchain mismatch from either supported local capture."""

import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("entry", choices=("local_compile", "local_log_download"))
parser.add_argument("capture", type=Path)
args = parser.parse_args()
failure = args.capture.read_text(encoding="utf-8")
if "release version 17 not supported" not in failure:
    parser.error("unrecognized toolchain failure")
print(json.dumps({"entry": args.entry, "category": "toolchain_mismatch"}))
