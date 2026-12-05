import json
import os
import subprocess
import sys
import time
from pathlib import Path


def test_worker_and_spawn_pool_emit_only_json(tmp_path: Path) -> None:
    path = tmp_path / "worker.log"
    (tmp_path / "import_warning_task.py").write_text(
        'import logging\nlogging.warning("import-time spawn check")\n'
    )
    command = [
        sys.executable,
        "-m",
        "celery",
        "-A",
        "bwd.apps.worker.main:app",
        "worker",
        "--pool=prefork",
        "--pool-start-method=spawn",
        "--concurrency=1",
        "--loglevel=INFO",
        "--include=import_warning_task",
        "--without-gossip",
        "--without-mingle",
        "--without-heartbeat",
    ]
    existing = os.environ.get("PYTHONPATH")
    pythonpath = f"{tmp_path}{os.pathsep}{existing}" if existing else str(tmp_path)
    with path.open("w") as stream:
        proc = subprocess.Popen(
            command,
            stdout=stream,
            stderr=subprocess.STDOUT,
            env={
                **os.environ,
                "PYTHONPATH": pythonpath,
                "BWD_REDIS_URL": "memory://",
                "BWD_LOG_LEVEL": "INFO",
            },
        )
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and proc.poll() is None:
                output = path.read_text()
                if "calling self.run()" in output and " ready." in output:
                    break
                time.sleep(0.05)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    output = path.read_text()
    assert proc.returncode == 0, output
    records = [json.loads(line) for line in output.splitlines()]
    assert all(record["request_id"] == "-" for record in records)
    assert all({"time", "level", "logger", "message", "pid"} <= record.keys() for record in records)
    assert any(record["pid"] == proc.pid and " ready." in record["message"] for record in records)
    assert any(
        record["pid"] != proc.pid and "calling self.run()" in record["message"]
        for record in records
    )
    assert any(
        record["pid"] != proc.pid and record["message"] == "import-time spawn check"
        for record in records
    )
    assert any("shutdown" in record["message"].lower() for record in records)
