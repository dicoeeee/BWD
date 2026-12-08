"""Time three call boundaries during a separate nine-test run, outside the full-suite timing."""

import subprocess
import sys
from collections import defaultdict
from time import perf_counter

import pytest
from sqlalchemy.orm import Session

from bwd.domains.kb._internal.embedding import OfflineSession

measurements = defaultdict(list)


def measure(label, method, *args, **kwargs):
    start = perf_counter()
    try:
        return method(*args, **kwargs)
    finally:
        measurements[label].append(perf_counter() - start)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    flush, run, init = Session.flush, subprocess.run, OfflineSession.__init__

    def timed_flush(*args, **kwargs):
        caller = sys._getframe(1).f_code.co_filename
        if caller.endswith(("workbench_fixtures.py", "test_weekly.py")):
            return measure("600-task fixture: explicit Session.flush()", flush, *args, **kwargs)
        return flush(*args, **kwargs)

    def timed_run(command, *args, **kwargs):
        if command[:2] == ["make", "kb-ci"]:
            return measure("make kb-ci subprocess", run, command, *args, **kwargs)
        return run(command, *args, **kwargs)

    def timed_init(*args, **kwargs):
        return measure(
            "offline ONNX session initialization (including pin checks)", init, *args, **kwargs
        )

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Session, "flush", timed_flush)
        patch.setattr(subprocess, "run", timed_run)
        patch.setattr(OfflineSession, "__init__", timed_init)
        return (yield)


def pytest_terminal_summary(terminalreporter):
    for label, seconds in sorted(measurements.items()):
        terminalreporter.write_line(
            f"{label}: {len(seconds)} calls, {sum(seconds):.4f}s cumulative"
        )
