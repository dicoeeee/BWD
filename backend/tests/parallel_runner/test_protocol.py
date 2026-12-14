"""Safety contracts independent of the current inventory and machine speed."""

import json
from pathlib import Path

import pytest

A = "tests/a.py::test_param[space :: ] [中文 / * ? ']"
B = "tests/a.py::test_param[second]"
C = "tests/new.py::test_new"
D = "tests/z.py::test_last"


@pytest.mark.parametrize("raw", ["", "0", "-2", "1.5", "two", " 1", "+1"])
def test_reject_invalid_worker_count(raw: str) -> None:
    from parallel_runner.schedule import worker_count

    with pytest.raises(ValueError, match="TEST_WORKERS"):
        worker_count(raw)


def test_largest_first_by_file_then_least_loaded(tmp_path: Path) -> None:
    from parallel_runner.schedule import plan, read_weights, worker_count

    history = tmp_path / "times.json"
    history.write_text(json.dumps({A: 3, B: 5, D: 7, "gone": 10000}))
    weights = read_weights(history)
    assert worker_count("2") == 2
    assert plan([C, D, A, B], weights, 2) == [[A, B], [D, C]]
    assert plan([A, B, D, C], weights, 2) == [[A, B], [D, C]]
    assert plan([A, B], weights, 20) == [[A, B]]
    assert plan([D, C], {}, 2) == [[C], [D]]
    with pytest.raises(ValueError, match="duplicate"):
        plan([A, A], {}, 2)


@pytest.mark.parametrize("data", ["", "[1]", '{"x": -1, "y": true, "z": NaN, "w": 1e999}'])
def test_corrupt_or_unknown_estimates(tmp_path: Path, data: str) -> None:
    from parallel_runner.schedule import plan, read_weights

    path = tmp_path / "times.json"
    assert read_weights(path) == {}
    path.write_text(data)
    assert read_weights(path) == {}
    assert plan([A, C], {}, 1) == [[A, C]]


def test_split_full_history_only() -> None:
    from parallel_runner.schedule import plan

    seeds = [
        "tests/test_demo_seed.py::test_" + name
        for name in (
            "repeat_seed_and_reset_touch_only_managed_main",
            "sync_after_seed_uses_ba_even_at_identical_timestamp",
            "seed_after_ba_reconciles_adoption_and_preserves_task_fields",
            "small[1]",
            "small[2]",
        )
    ]
    assert plan(seeds, {}, 6) == [[seeds[1]], [seeds[0]], [seeds[2]], seeds[3:]]


def test_counter_detects_omission_even_when_total_matches() -> None:
    from parallel_runner.protocol import exact

    exact([A, B], [B, A], "executed")
    with pytest.raises(ValueError, match="missing.*duplicate"):
        exact([A, B], [A, A], "executed")
    with pytest.raises(ValueError, match="unexpected"):
        exact([A, B], [A, C], "collected")


def test_reconcile_requires_all_phases_and_preserves_special_ids() -> None:
    from parallel_runner.protocol import reconcile

    phases = [[n, p, "passed", 1.5, ""] for n in (A, B) for p in ("setup", "call", "teardown")]
    assert reconcile([A, B], phases) == {A: 4.5, B: 4.5}
    for invalid in [phases[:-1], phases[:3] * 2, phases + phases[2:3], phases[::-1]]:
        with pytest.raises(ValueError):
            reconcile([A, B], invalid)
    for outcome in ["failed", "skipped", "rerun"]:
        with pytest.raises(ValueError, match="teardown"):
            reconcile([A, B], [*phases[:-1], [B, "teardown", outcome, 1.0, ""]])


def test_only_expected_skip_and_reason() -> None:
    from parallel_runner.protocol import reconcile

    live = "tests/contracts/test_agent_runtime.py::test_live_icode_zero_business_data"
    skip = [live, "setup", "skipped", 1, "BWD_RUN_LIVE_ICODE_SMOKE=1"]
    end = [live, "teardown", "passed", 2, ""]
    assert reconcile([live], [skip, end]) == {live: 3}
    for node, reason in [(A, skip[-1]), (live, "different")]:
        with pytest.raises(ValueError, match="skip"):
            reconcile([str(node)], [[node, *skip[1:-1], reason], [node, *end[1:]]])
