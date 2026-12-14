"""Exercise the real supervisor against small, isolated suites (no recursive discovery)."""

import json
import os
import signal
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from shutil import copyfile
from time import monotonic, sleep
from types import FrameType

import pytest
from sqlalchemy import Engine

from bwd.adapters.mock.storage import MinioStorage
from bwd.kernel.settings import Settings

TESTS = Path(__file__).resolve().parents[1]
COMMAND = [sys.executable, str(TESTS / "run_parallel.py")]
GUARDED = ("PYTEST_ARGS", "PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTHONWARNINGS")


def project(root: Path) -> Path:
    cwd = root / "backend"
    (cwd / "tests").mkdir(parents=True)
    (cwd / "pytest.ini").write_text("[pytest]\ntestpaths = tests\naddopts = --strict-markers\n")
    return cwd


def environment(**extra: str) -> dict[str, str]:
    # Serial pytest owns the caller's settings. Only an explicit probe may pass
    # one of these options to the separate full-suite entry point.
    env = {k: v for k, v in os.environ.items() if k not in GUARDED}
    return {**env, "TEST_WORKERS": "2", **extra}


def cancel(proc: subprocess.Popen[str], error: BaseException) -> None:
    # Only the supervisor can reap its workers, each in its own session.
    proc.send_signal(signal.SIGINT)
    try:
        output, _ = proc.communicate(timeout=100)  # allow its 90s teardown deadline
    except subprocess.TimeoutExpired:
        message = f"supervisor {proc.pid} unresponsive, worker cleanup unconfirmed"
        error.add_note(message)
        print(message, file=sys.stderr, flush=True)
        proc.kill()
        output, _ = proc.communicate()
    error.add_note(f"supervisor {proc.pid} exit={proc.returncode}\n{output}")


@contextmanager
def supervisor(
    cwd: Path, env: dict[str, str] | None = None, *, new_session: bool = False
) -> Iterator[subprocess.Popen[str]]:
    # Defer SIGINT through Popen so a signal cannot lose the new child's handle.
    interrupted = False

    def defer(signum: int, frame: FrameType | None) -> None:
        nonlocal interrupted
        interrupted = True

    previous = signal.signal(signal.SIGINT, defer)
    try:
        proc = subprocess.Popen(
            COMMAND,
            cwd=cwd,
            env=environment() if env is None else env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=new_session,
        )
    except BaseException:
        signal.signal(signal.SIGINT, previous)
        raise
    with proc:
        try:
            signal.signal(signal.SIGINT, previous)
            if interrupted:
                raise KeyboardInterrupt
            yield proc
        except BaseException as error:
            if proc.poll() is None:
                cancel(proc, error)
            raise


def run(cwd: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    with supervisor(cwd, environment(**extra)) as proc:
        output, _ = proc.communicate(timeout=40)
        return subprocess.CompletedProcess(COMMAND, proc.returncode, output)


@pytest.mark.parametrize("option", GUARDED)
def test_no_inherited_selection(tmp_path: Path, option: str) -> None:
    value = {"PYTHONWARNINGS": "default", "PYTEST_PLUGINS": "doctest"}.get(option, "-k partial")
    result = run(project(tmp_path), **{option: value})
    assert result.returncode and f"{option} is unsupported" in result.stdout


def test_failure_and_truncation_keep_history(tmp_path: Path) -> None:
    cwd = project(tmp_path)
    tests = cwd / "tests"
    (tests / "test_ok.py").write_text(
        "import pytest\n@pytest.mark.parametrize('x', [1, 2], ids=['a :: b] [*?', '空 格'])\n"
        "def test_ok(x): assert x\n"
    )
    base = tmp_path / ".local_runtime/parallel"
    history = base / "times.json"
    history.parent.mkdir(parents=True)
    history.write_text('{"obsolete": 321}')
    broken = tests / "test_bad.py"
    broken.write_text("def test_bad(): assert False, 'failure evidence'\n")
    failed = run(cwd)
    assert failed.returncode and "test_bad" in failed.stdout, failed.stdout
    assert history.read_text() == '{"obsolete": 321}'
    # Simulate a truncated file even though the worker exited 0.
    broken.write_text(
        "import atexit, pathlib\ndef test_bad(pytestconfig):\n"
        "    path = pathlib.Path(pytestconfig.getoption('basetemp')).parent / 'report.json'\n"
        "    atexit.register(path.write_text, '{')\n"
    )
    truncated = run(cwd)
    assert truncated.returncode and "report.json" in truncated.stdout, truncated.stdout
    assert history.read_text() == '{"obsolete": 321}'
    broken.write_text("def test_bad(): pass\n")
    ok = run(cwd)
    assert ok.returncode == 0, ok.stdout
    assert len(json.loads(history.read_text())) == 3
    assert "obsolete" not in history.read_text()
    print("Failure, truncation and successful peer", failed.stdout, truncated.stdout, ok.stdout)


@contextmanager
def holding(root: Path, working: Engine) -> Iterator[tuple[subprocess.Popen[str], Path]]:
    cwd = project(root)
    targets = cwd / "tests/contracts"
    targets.mkdir()
    for name in ("conftest.py", "contracts/conftest.py"):
        copyfile(TESTS / name, cwd / "tests" / name)
    copyfile(TESTS / "contracts/runtime_worker.py", targets / "test_hold.py")
    env = environment(BWD_DATABASE_URL=working.url.render_as_string(hide_password=False))
    with supervisor(cwd, env) as proc:
        deadline = monotonic() + 60
        while not (ready := list(root.rglob("ready.json"))):
            assert proc.poll() is None, proc.communicate()[0]
            assert monotonic() < deadline, "worker never acquired resources"
            sleep(0.05)
        yield proc, ready[0]
        (ready[0].parent / "finish").touch()
        proc.wait(timeout=70)


def test_interrupt_runner_with_live_peer(
    tmp_path: Path,
    db_factory: Callable[[], AbstractContextManager[Engine]],
) -> None:
    client = MinioStorage(Settings()).client

    def check(path: Path, live: bool) -> None:
        registry = json.loads(path.read_text())
        with working.connect() as conn:
            names = {r[0] for r in conn.exec_driver_sql("SELECT datname FROM pg_database")}
        for key in ("databases", "buckets"):
            assert len(registry[key]) == 2
        for name in registry["databases"]:
            assert (name in names) is live
        for bucket in registry["buckets"]:
            assert client.bucket_exists(bucket) is live
        if not live:
            pid = json.loads((path.parent / "process.json").read_text())["pid"]
            with pytest.raises(ProcessLookupError):
                os.killpg(pid, 0)
        print("live", live, registry)

    with db_factory() as working:
        with working.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE sentinel AS SELECT 42 AS value")
        with (
            holding(tmp_path / "a", working) as (first, a),
            holding(tmp_path / "b", working) as (
                peer,
                b,
            ),
        ):
            check(a, True)
            check(b, True)
            first.send_signal(signal.SIGINT)
            out = first.communicate(timeout=60)[0]
            print("interrupt", first.returncode, out)
            assert first.returncode and "interrupt" in out.lower()
            assert not (tmp_path / "a/.local_runtime/parallel/times.json").exists()
            check(a, False)
            assert peer.poll() is None
            check(b, True)
            (b.parent / "finish").touch()
            out = peer.communicate(timeout=60)[0]
            print("peer", peer.returncode, out)
            assert peer.returncode == 0, out
            check(b, False)
        with working.connect() as conn:
            assert conn.exec_driver_sql("SELECT * FROM sentinel").all() == [(42,)]
        print("working sentinel preserved, both worker groups gone")


@pytest.mark.parametrize(
    ("source", "marker"),
    [
        ("raise RuntimeError('bad collection')", "bad collection"),
        ("def test_crash(): import os; os._exit(23)", "exit=23"),
        ("def test_skip(): import pytest; pytest.skip('other')", "unexpected skip"),
        ("def test_warn(): import warnings; warnings.warn('visible')", "visible"),
        (
            "import pytest\n@pytest.fixture\ndef fail():\n    yield\n    assert False\n"
            "def test_teardown(fail): pass",
            "teardown: failed",
        ),
    ],
    ids=["collection", "crash", "unexpected-skip", "warning", "teardown"],
)
def test_abnormal_exits(tmp_path: Path, source: str, marker: str) -> None:
    cwd = project(tmp_path)
    (cwd / "tests/test_error.py").write_text(source + "\n")
    result = run(cwd)
    assert result.returncode and marker in result.stdout, result.stdout
    assert not (tmp_path / ".local_runtime/parallel/times.json").exists()
    print(marker, result.returncode, result.stdout[-550:])
