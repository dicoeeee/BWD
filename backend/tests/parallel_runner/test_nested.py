"""Exercise the self-test helper inside an actual parallel worker."""

import json
import os
import signal
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep

import pytest

from parallel_runner import test_process as runner

HOLD = """
import os
from pathlib import Path
from time import monotonic, sleep

def test_hold():
    try:
        Path("starting").write_text(f"{os.getpid()} {os.getppid()}")
        Path("starting").replace("ready")
        deadline = monotonic() + 45
        while not Path("release").exists():
            assert monotonic() < deadline
            sleep(0.02)
    finally:
        sleep(0.1)
        Path("closed").write_text(str(os.getppid()))

def test_next():
    Path("continued").touch()
"""

NEST = """
import os
from pathlib import Path
from parallel_runner.test_process import run

def test_outer():
    Path("worker").write_text(str(os.getpid()))
    assert run(Path("../../inner/backend").resolve()).returncode == 0
"""

HISTORY = '{"existing": 42}'


def prepare(root: Path, source: str) -> Path:
    cwd = runner.project(root)
    (cwd / "tests/test_probe.py").write_text(source)
    history = root / ".local_runtime/parallel/times.json"
    history.parent.mkdir(parents=True)
    history.write_text(HISTORY)
    return cwd


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@contextmanager
def active(cwd: Path, probe: Path) -> Iterator[tuple[subprocess.Popen[str], int, int]]:
    try:
        with runner.supervisor(cwd, new_session=True) as proc:
            deadline = monotonic() + 30
            while not (probe / "ready").exists():
                assert proc.poll() is None, proc.communicate()[0]
                assert monotonic() < deadline, "probe not ready"
                sleep(0.02)
            child, supervisor = map(int, (probe / "ready").read_text().split())
            yield proc, child, supervisor
            (probe / "release").touch()
            proc.wait(timeout=60)
    finally:
        # Also release a stray worker if a regression caused its supervisor to die.
        (probe / "release").touch()
        if (probe / "ready").exists():
            pid = int((probe / "ready").read_text().split()[0])
            deadline = monotonic() + 10
            while alive(pid):
                assert monotonic() < deadline, f"probe {pid} survived release"
                sleep(0.02)


def test_outer_interrupt_reaps_nested_runner_and_preserves_peer(tmp_path: Path) -> None:
    outer = prepare(tmp_path / "outer", NEST)
    inner = prepare(tmp_path / "inner", HOLD)
    peer = prepare(tmp_path / "peer", HOLD)
    with (
        active(peer, peer) as (other, survivor, owner),
        active(outer, inner) as (
            top,
            nested,
            scheduler,
        ),
    ):
        worker = int((outer / "worker").read_text())
        pids = [top.pid, worker, scheduler, nested]
        assert len(set(pids)) == 4 and all(map(alive, pids))
        os.killpg(top.pid, signal.SIGINT)
        out = top.communicate(timeout=30)[0]
        remaining = [pid for pid in pids if alive(pid)]
        print("outer/worker/inner/worker", pids, "exit", top.returncode, "alive", remaining, out)
        assert top.returncode == 130
        assert not remaining
        assert (inner / "closed").read_text() == str(scheduler)
        assert not (inner / "continued").exists()
        for cwd in (outer, inner):
            assert (cwd.parent / ".local_runtime/parallel/times.json").read_text() == HISTORY
        assert other.pid == owner and other.poll() is None and alive(survivor)
        assert not (peer / "closed").exists()
        (peer / "release").touch()
        assert other.communicate(timeout=30)[0].count("2 passed") == 1
        assert other.returncode == 0 and not alive(survivor)
        assert (peer / "continued").exists()
        print("peer", owner, survivor, "exit 0, original parents, history unchanged")


@pytest.mark.parametrize(
    "option,value", [("PYTHONWARNINGS", "default"), ("PYTEST_PLUGINS", "doctest")]
)
def test_inherited_serial_environment_stays_in_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, option: str, value: str
) -> None:
    monkeypatch.setenv(option, value)
    cwd = runner.project(tmp_path)
    (cwd / "tests/test_ok.py").write_text("def test_ok(): pass\n")
    result = runner.run(cwd)
    assert os.environ[option] == value
    assert result.returncode == 0, result.stdout
    assert len(json.loads((tmp_path / ".local_runtime/parallel/times.json").read_text())) == 1


def test_timeout_waits_for_worker_before_propagating(tmp_path: Path) -> None:
    cwd = prepare(tmp_path, HOLD)
    try:
        with pytest.raises(subprocess.TimeoutExpired) as timeout, runner.supervisor(cwd) as proc:
            deadline = monotonic() + 30
            while not (cwd / "ready").exists():
                assert proc.poll() is None, proc.communicate()[0]
                assert monotonic() < deadline
                sleep(0.02)
            worker, owner = map(int, (cwd / "ready").read_text().split())
            proc.communicate(timeout=0.01)
        assert timeout.value.timeout == 0.01
        assert owner == proc.pid and not alive(worker) and not alive(owner)
        assert (cwd / "closed").read_text() == str(owner)
        assert not (cwd / "continued").exists()
        assert (tmp_path / ".local_runtime/parallel/times.json").read_text() == HISTORY
        print("timeout preserved, supervisor and worker gone", owner, worker)
    finally:
        (cwd / "release").touch()
