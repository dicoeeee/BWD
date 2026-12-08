"""Rebuild the inventories, phase totals and per-node comparison from the four make logs."""

import re
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
PHASES = ("setup", "call", "teardown")
RESULT = re.compile(r"^(tests/.+?) (PASSED|SKIPPED|FAILED|ERROR)\s+\[\s*\d+%\]$")
DURATION = re.compile(r"^([\d.]+)s (setup|call|teardown)\s+(tests/.+)$")
SKIP = re.compile(r"^SKIPPED \[1\] ([^:]+):\d+: (.+)$")


def write_lines(name, lines):
    path = HERE / name
    content = "".join(line + "\n" for line in lines)
    if path.exists():
        if path.read_text() == content:
            return
        if name.startswith("baseline-"):
            raise ValueError(f"Frozen baseline file differs: {name}")
    path.write_text(content)


def domain(node):
    path = node.partition("::")[0].split("/")
    return path[1] if len(path) > 2 else path[1].removeprefix("test_").removesuffix(".py")


def read_run(label):
    collection = (HERE / f"{label}-collection.log").read_text().splitlines()
    nodes = sorted(line for line in collection if line.startswith("tests/") and "::" in line)
    assert len(set(nodes)) == len(nodes)
    assert any(line.startswith(f"{len(nodes)} tests collected in ") for line in collection)
    lines = (HERE / f"{label}-test.log").read_text().splitlines()
    outcomes, skips = {}, []
    phases = defaultdict(dict)
    for line in lines:
        if match := RESULT.fullmatch(line):
            node, status = match.groups()
            assert node not in outcomes, node
            outcomes[node] = status
        elif match := DURATION.fullmatch(line):
            seconds, phase, node = match.groups()
            assert phase not in phases[node], (node, phase)
            phases[node][phase] = float(seconds)
        elif match := SKIP.fullmatch(line):
            skips.append(match.groups())
    assert set(nodes) == outcomes.keys() == phases.keys()
    assert Counter(outcomes.values()) == {"PASSED": len(nodes) - 1, "SKIPPED": 1}
    (skipped,) = [node for node in nodes if outcomes[node] == "SKIPPED"]
    (skip,) = skips
    assert skipped.partition("::")[0] == skip[0]
    totals = defaultdict(Counter)
    for node in nodes:
        expected = {"setup", "teardown"} if node == skipped else set(PHASES)
        assert phases[node].keys() == expected, (node, phases[node])
        totals[domain(node)].update(phases[node])
    write_lines(f"{label}-node-ids.txt", nodes)
    write_lines(f"{label}-skip.tsv", ["node_id\treason", f"{skipped}\t{skip[1]}"])
    clock = next(line for line in lines if line.startswith("real "))
    print(f"{label} | {len(nodes)} nodes | {clock}")
    print("domain\tsetup_s\tcall_s\tteardown_s\ttotal_s")
    for name, counts in sorted(totals.items()):
        values = [counts[p] for p in PHASES]
        print(name + "\t" + "\t".join(f"{n:.2f}" for n in [*values, sum(values)]))
    return outcomes, (skipped, skip[1])


if __name__ == "__main__":
    before, skip_before = read_run("baseline")
    assert len(before) == 773
    assert skip_before == (
        "tests/contracts/test_agent_runtime.py::test_live_icode_zero_business_data",
        "BWD_RUN_LIVE_ICODE_SMOKE=1",
    )
    if (HERE / "optimized-test.log").exists():
        after, skip_after = read_run("optimized")
        assert skip_before == skip_after
        assert before.items() <= after.items(), "missing node or changed outcome"
        added = sorted(after.keys() - before.keys())
        assert all(node.startswith("tests/runtime/") for node in added)
        write_lines("added-node-ids.txt", added)
        rows = [f"{node}\t{before.get(node, 'ADDED')}\t{after[node]}" for node in sorted(after)]
        write_lines("node-parity.tsv", ["node_id\tbaseline\toptimized", *rows])
        print(f"{len(before)} matched, {len(after) - len(before)} added, 0 missing or changed")
