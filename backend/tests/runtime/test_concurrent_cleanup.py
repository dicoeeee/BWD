import json
import os
import signal
import subprocess
import sys
from contextlib import contextmanager
from time import monotonic, sleep

from runtime_resources import existing_databases
from sqlalchemy import inspect

from bwd.adapters.mock.storage import MinioStorage
from bwd.kernel.settings import ROOT, Settings


@contextmanager
def worker(root, working):
    root.mkdir()
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "--basetemp",
        str(root / "tmp"),
        "tests/contracts/runtime_worker.py",
    ]
    env = {
        **os.environ,
        "PYTEST_ADDOPTS": "",
        "BWD_DATABASE_URL": working.url.render_as_string(hide_password=False),
    }
    with (
        (root / "pytest.log").open("w") as log,
        subprocess.Popen(
            command,
            cwd=ROOT / "backend",
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        ) as process,
    ):
        try:
            yield process
        finally:
            # An assertion in the parent must also release a peer that still owns live fixtures.
            (root / "finish").touch()
            process.wait(timeout=60)


def ready(root, process):
    deadline = monotonic() + 60
    while not (root / "ready.json").exists():
        assert process.poll() is None, (root / "pytest.log").read_text()
        assert monotonic() < deadline, "child did not acquire its fixtures"
        sleep(0.05)
    return json.loads((root / "ready.json").read_text())


def check_resources(registry, client, *, live):
    databases = set(registry["databases"])
    assert existing_databases(databases) == (databases if live else set())
    for bucket in registry["buckets"]:
        assert client.bucket_exists(bucket) is live, bucket


def test_concurrent_processes_clean_their_own_resources_after_sigint(tmp_path, db_factory):
    client = MinioStorage(Settings()).client
    a, b = tmp_path / "interrupted", tmp_path / "survivor"
    # Give both children a real, nonempty working DB, separate from the developer's database.
    with db_factory() as working:
        with working.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE working_guard (value text PRIMARY KEY)")
            conn.exec_driver_sql("INSERT INTO working_guard VALUES ('untouched')")
        with worker(a, working) as first, worker(b, working) as second:
            first_names, second_names = ready(a, first), ready(b, second)
            for kind in ("databases", "buckets"):
                assert len(first_names[kind]) == len(second_names[kind]) == 2
                assert set(first_names[kind]).isdisjoint(second_names[kind])
            for names in (first_names, second_names):
                assert working.url.database not in names["databases"]
                check_resources(names, client, live=True)
            first.send_signal(signal.SIGINT)
            assert first.wait(timeout=60) == 2, (a / "pytest.log").read_text()
            assert "KeyboardInterrupt" in (a / "pytest.log").read_text()
            check_resources(first_names, client, live=False)
            assert second.poll() is None
            check_resources(second_names, client, live=True)
            (b / "finish").touch()
            assert second.wait(timeout=60) == 0, (b / "pytest.log").read_text()
            check_resources(second_names, client, live=False)
        with working.connect() as conn:
            assert inspect(conn).get_table_names() == ["working_guard"]
            assert conn.exec_driver_sql("SELECT value FROM working_guard").all() == [("untouched",)]
        print("SIGINT exit 2 and peer exit 0, both registries cleared:", first_names, second_names)
