"""Opt-in full suite supervisor. Run via make test-parallel in the locked environment."""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep
from types import FrameType

from parallel_runner.protocol import exact, read_report
from parallel_runner.schedule import plan, read_weights, unit, worker_count

WORKER = Path(__file__).with_name("parallel_worker.py")
BASE = Path.cwd().parent / ".local_runtime/parallel"


@dataclass
class Process:
    root: Path
    assigned: list[str] | None
    child: subprocess.Popen[bytes]
    start: float
    status: int | None = None
    error: str = ""

    @classmethod
    def launch(cls, root: Path, assigned: list[str] | None) -> "Process":
        root.mkdir()
        (root / "assigned.json").write_text(json.dumps(assigned))
        # Historical seed replays validate destinations against the system temp root.
        # Keep --basetemp below it, including when the checkout is not under /tmp.
        tmp = root
        env = dict(
            os.environ, TMPDIR=str(tmp), TMP=str(tmp), TEMP=str(tmp), PYTHONDONTWRITEBYTECODE="1"
        )
        command = [sys.executable, "-B", str(WORKER), str(root)]
        start = monotonic()
        with (root / "pytest.log").open("wb") as log:
            child = subprocess.Popen(
                command, env=env, start_new_session=True, stdout=log, stderr=subprocess.STDOUT
            )
        return cls(root, assigned, child, start)

    def send(self, sig: int) -> None:
        try:
            os.killpg(self.child.pid, sig)
        except ProcessLookupError:
            pass

    def finish(self, code: int) -> None:
        self.status = code
        try:
            os.killpg(self.child.pid, 0)
        except ProcessLookupError:
            pass
        else:
            self.error = "incomplete cleanup: lingering child process group"
            self.send(signal.SIGTERM)
            sleep(0.5)
            self.send(signal.SIGKILL)
        elapsed = monotonic() - self.start
        info = {
            "command": self.child.args,
            "pid": self.child.pid,
            "exit": code,
            "wall": elapsed,
            "error": self.error,
        }
        try:
            (self.root / "process.json").write_text(json.dumps(info, indent=2))
        except OSError as exc:
            self.error += f" cannot record process status: {exc}"
        print(f"{self.root.name} exit={code} wall={elapsed:.2f}s{self.error}", flush=True)

    def result(self, inventory: list[str] | None) -> tuple[list[str], dict[str, float]]:
        path = self.root / "report.json"
        try:
            result = read_report(path, inventory, self.assigned)
            if self.status != 0 or self.error:
                raise ValueError(self.error or "abnormal termination")
            return result
        except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
            log = self.root / "pytest.log"
            print(log.read_text(errors="replace")[-2000:], file=sys.stderr)
            cleanup = "see pytest.log for cleanup" if path.exists() else "cleanup unconfirmed"
            raise ValueError(f"{path}: {exc}, exit={self.status}, {cleanup}") from exc


class Supervisor:
    def __init__(self) -> None:
        self.interrupt = 0

    def cancel(self, signum: int, frame: FrameType | None) -> None:
        self.interrupt = signum

    def wait(self, jobs: list[Process], abort: bool) -> None:
        deadline = None
        while active := [job for job in jobs if job.status is None]:
            if (abort or self.interrupt) and deadline is None:
                print("Interrupted, waiting for worker teardown", flush=True)
                deadline = monotonic() + 90
                for job in active:
                    job.child.send_signal(signal.SIGINT)
            for job in active:
                if (code := job.child.poll()) is not None:
                    job.finish(code)
                elif deadline and monotonic() > deadline:
                    print(f"{job.root}: teardown timeout, cleanup unconfirmed", file=sys.stderr)
                    job.send(signal.SIGKILL)
                    job.finish(job.child.wait())
            sleep(0.05)

    def execute(
        self, tasks: Sequence[tuple[Path, list[str] | None]], inventory: list[str] | None = None
    ) -> tuple[list[str], dict[str, float]]:
        jobs: list[Process] = []
        abort = True
        try:
            for root, assigned in tasks:
                if self.interrupt:
                    break
                jobs.append(Process.launch(root, assigned))
            abort = False
        finally:
            self.wait(jobs, abort)
        ids: list[str] = []
        durations: dict[str, float] = {}
        errors: list[str] = []
        for job in jobs:
            try:
                selected, costs = job.result(inventory)
                ids.extend(selected)
                durations.update(costs)
            except ValueError as exc:
                errors.append(str(exc))
            path = job.root / "tmp"
            if path.exists():
                try:
                    shutil.rmtree(path)
                except OSError as exc:
                    errors.append(f"incomplete cleanup of {path}: {exc}")
        if self.interrupt:
            errors.append(f"interrupted by signal {self.interrupt}")
        if errors:
            raise ValueError("\n".join(errors))
        return ids, durations

    def run(self, root: Path, workers: int) -> None:
        ids, _ = self.execute([(root / "collect", None)])
        self.run_inventory(root, workers, ids)

    def run_inventory(
        self, root: Path, workers: int, inventory: list[str], subset: list[str] | None = None
    ) -> None:
        ids = inventory if subset is None else subset
        history = BASE / "times.json"
        weights = read_weights(history)
        batches = plan(ids, weights, workers)
        print(f"collected={len(ids)} workers={len(batches)} history={len(weights)}", flush=True)
        planned = [(root / f"w{i}", batch) for i, batch in enumerate(batches, 1)]
        selected, times = self.execute(planned, inventory)
        exact(ids, selected, "all workers")
        exact(ids, list(times), "recorded durations")
        totals: dict[str, float] = {}
        skips: list[str] = []
        for path, batch in planned:
            skips.extend(json.loads((path / "report.json").read_bytes())["skips"])
            for node in batch:
                key = unit(node)
                totals[key] = totals.get(key, 0) + times[node]
        label = "" if subset is None else "test-affected: "
        print(f"{label}{len(ids) - len(skips)} passed, {len(skips)} skipped, 0 warnings")
        for name in sorted(totals, key=totals.__getitem__, reverse=True)[:8]:
            print(f"{totals[name]:.2f}s {name}")
        (root / "groups.json").write_text(json.dumps(totals, indent=2))
        if subset is not None:
            if self.interrupt:
                raise ValueError("interrupted during test-affected")
            return
        tmp = root / "times.tmp"
        tmp.write_text(json.dumps(times, indent=2))
        if self.interrupt:
            raise ValueError("interrupted before publishing measurements")
        tmp.replace(history)


def configure(supervisor: Supervisor) -> int:
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, supervisor.cancel)
    for option in ("PYTEST_ARGS", "PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTHONWARNINGS"):
        if os.environ.get(option, "").strip():
            raise ValueError(f"{option} is unsupported, use make test for selection")
    if len(sys.argv) > 1:
        raise ValueError("no test filters allowed")
    return worker_count(os.environ.get("TEST_WORKERS", "6"))


def main() -> int:
    supervisor = Supervisor()
    try:
        workers = configure(supervisor)
        BASE.mkdir(parents=True, exist_ok=True)
        root = Path(tempfile.mkdtemp(dir=BASE, prefix="run-"))
        print(f"Run: {root}", flush=True)
        supervisor.run(root, workers)
    except (OSError, ValueError) as exc:
        print(f"test-parallel failed: {exc}", file=sys.stderr)
        return 128 + supervisor.interrupt if supervisor.interrupt else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
