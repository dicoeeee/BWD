"""One isolated pytest process. Use item objects, never shell-parsed test names."""

from __future__ import annotations

import json
import os
import shutil
import signal
import sys
import traceback
from collections.abc import Generator
from pathlib import Path
from types import FrameType
from warnings import WarningMessage

import pytest


class Recorder:
    def __init__(self, assigned: list[str] | None, journal: Path):
        self.journal = journal
        self.assigned = assigned
        self.discovered: list[str] = []
        self.selected: list[str] = []
        self.phases: list[list[object]] = []
        self.warnings: list[str] = []
        self.errors: list[str] = []
        self.skips: list[str] = []
        self.in_call = False
        self.cancelled = False

    def cancel(self, signum: int, frame: FrameType | None) -> None:
        # Never interrupt fixture creation/finalizers halfway through a resource operation.
        self.cancelled = True
        if self.in_call:
            raise KeyboardInterrupt

    def pytest_itemcollected(self, item: pytest.Item) -> None:
        self.discovered.append(item.nodeid)

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if not report.passed:
            self.errors.append(f"{report.nodeid}: {report.outcome} {report.longrepr}")

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(
        self, config: pytest.Config, items: list[pytest.Item]
    ) -> None:
        if config.getini("addopts") not in ([], ["--strict-markers"]):
            raise pytest.UsageError("unexpected pytest addopts; check for collection filters")
        if self.assigned is not None:
            # Cost determines placement only. Keep serial order within each session:
            # the DB constraints must see migrated before gate fixtures write to it.
            assigned = set(self.assigned)
            removed = [i for i in items if i.nodeid not in assigned]
            config.hook.pytest_deselected(items=removed)
            items[:] = [i for i in items if i.nodeid in assigned]

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        self.selected = [item.nodeid for item in session.items]

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_setup(self, item: pytest.Item) -> None:
        if self.cancelled:
            raise KeyboardInterrupt

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_call(self, item: pytest.Item) -> Generator[None]:
        self.in_call = True
        try:
            if self.cancelled:
                raise KeyboardInterrupt
            yield
        finally:
            self.in_call = False

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        reason = ""
        if report.skipped:
            self.skips.append(report.nodeid)
            if isinstance(report.longrepr, tuple):
                reason = report.longrepr[2].removeprefix("Skipped: ")
        if hasattr(report, "wasxfail"):
            self.errors.append(f"unexpected xfail/xpass: {report.nodeid}")
        row: list[object] = [report.nodeid, report.when, report.outcome, report.duration, reason]
        # Each worker owns a private file. Commit the phase before pytest can
        # enter another test, even if that test terminates via os._exit().
        with self.journal.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        self.phases.append(row)

    def pytest_warning_recorded(
        self, warning_message: WarningMessage, when: str, nodeid: str
    ) -> None:
        self.warnings.append(f"{when} {nodeid}: {warning_message}")


def main(root: Path) -> int:
    plan = json.loads((root / "assigned.json").read_bytes())
    plugin = Recorder(plan, root / "phases.jsonl")
    signal.signal(signal.SIGINT, plugin.cancel)
    args = ["-q", "-rs", "-p", "no:cacheprovider", "--basetemp", str(root / "tmp")]
    if plan is None:
        args.append("--collect-only")
    code = pytest.main(args, plugins=[plugin])
    cleanup = "verified"
    resources = sys.modules.get("runtime_resources")
    if resources is not None:
        registry = resources.created
        try:
            registry.verify_cleanup()
        except Exception:
            cleanup = "incomplete"
            traceback.print_exc()
            plugin.errors.append("incomplete resource cleanup")
        print(
            "Exact-name check:",
            cleanup,
            len(registry.databases),
            "DBs,",
            len(registry.buckets),
            "buckets",
        )
    if plugin.cancelled:
        plugin.errors.append("interrupted")
    # Git copies can contain thousands of files. Release each private tree as
    # its worker finishes, while slower sessions are still running.
    temp = root / "tmp"
    if temp.exists():
        try:
            shutil.rmtree(temp)
        except OSError as exc:
            cleanup = "incomplete"
            plugin.errors.append(f"temporary cleanup: {exc}")
    report = {**vars(plugin), "exit": int(code), "cleanup": cleanup, "pytest_args": args}
    report.pop("journal")
    (root / "report.json").write_text(json.dumps(report))
    return int(code) or int(bool(plugin.errors or plugin.warnings))


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
