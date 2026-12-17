"""Exercise make demo against disposable resources, then verify demo-reset via the API."""
import json
import os
import signal
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from runtime_resources import created, disposable_database, local_bucket

from bwd.apps.bootstrap import build_storage
from bwd.kernel.settings import ROOT, Settings

http = build_opener(ProxyHandler({}))
host = "127.0.0.1"


def port():
    with socket.socket() as s:
        s.bind((host, 0))
        return s.getsockname()[1]


def get(origin, path):
    request = Request(origin + path, headers={"X-BWD-User": "reviewer"})
    with http.open(request, timeout=10) as response:
        return json.load(response)


def wait_for(process, origin):
    for _ in range(1200):
        if process.poll() is not None:
            raise RuntimeError("demo exited early")
        try:
            get(origin, "/readyz")
            return
        except (URLError, TimeoutError):
            time.sleep(0.2)
    raise TimeoutError("demo readiness")


@contextmanager
def serve(env):
    print("$ make demo")
    process = subprocess.Popen(["make", "demo"], cwd=ROOT, env=env, start_new_session=True)
    try:
        yield process
    finally:
        if process.poll() is None:
            # Interrupt only this launch's Python supervisor. uv also forwards
            # group signals, which would otherwise interrupt its child cleanup.
            rows = subprocess.check_output(["ps", "-axo", "pid,pgid,comm"], text=True)
            owners = []
            for line in rows.splitlines()[1:]:
                pid, group, name = line.split(None, 2)
                if group == str(process.pid) and Path(name).name.lower().startswith("python"):
                    owners.append(int(pid))
            print("Stopping this demo via its supervisor", owners)
            if len(owners) == 1:
                os.kill(owners[0], signal.SIGINT)
            else:
                os.killpg(process.pid, signal.SIGINT)
        print("Supervisor stopped", process.wait(timeout=25))


def snapshot(origin):
    active = get(origin, "/api/v1/releases/active")
    history = get(origin, "/api/v1/releases")
    assert sorted(r["release_id"] for r in history) == [f"rel-00{i}" for i in range(1, 6)]
    assert all(r["status"] == "completed" for r in history)
    assert get(origin, "/api/v1/releases/eligibility?batch_run_id=demo-gate-11b")["eligible"]
    assert get(origin, "/api/v1/dev/mock-faults")["platform_a_mode"] == "normal"
    print("Seed history 5 completed, no open lock, demo-gate-11b eligible", active)
    return active


def run(engine, work, settings):
    web_port, api_port = port(), port()
    origin = f"http://{host}:{api_port}"
    env = dict(os.environ, BWD_DATABASE_URL=settings.postgres_dsn,
               BWD_API_HOST=host, BWD_WEB_HOST=host, BWD_API_PORT=str(api_port),
               BWD_WEB_PORT=str(web_port), BWD_STORAGE_BUCKET=settings.storage_bucket,
               BWD_DEMO_GIT_DIR=str(work / "git"), BWD_EVAL_BUNDLE_DIR=str(work / "bundles"),
               BWD_PLATFORM_A_STATE_FILE=str(work / "platform.json"), BWD_SEED_PROFILE="multi",
               BWD_REDIS_URL="redis://127.0.0.1:6379/15", BWD_TICKET16_DEMO="1",
               BWD_EVAL_FAST_DEMO_MODE="false", BWD_LOG_LEVEL="INFO",
               PATH=str(ROOT / ".local_runtime/node/bin") + ":" + os.environ["PATH"])
    print("Disposable", engine.url.database, settings.storage_bucket, web_port, api_port)
    with serve(env) as proc:
        wait_for(proc, origin)
        wait_for(proc, f"http://{host}:{web_port}")
        initial = snapshot(origin)
        subprocess.run([str(ROOT / "web/node_modules/.bin/playwright"), "test",
                        "16-web-eval-release.spec.ts", "--grep", "全栈演示专用",
                        "--output", work / "results"], cwd=ROOT / "web", env=env, check=True)
        assert any(r["status"] == "rolled_back_manual" for r in get(origin, "/api/v1/releases"))
        print("$ make demo-reset")
        subprocess.run(["make", "demo-reset"], cwd=ROOT, env=env, check=True)
        assert initial == snapshot(origin)
        print("Verified reset of all seeded Skill versions, digests, KB, timeline and eligibility.")


if __name__ == "__main__":
    with TemporaryDirectory(dir=ROOT / ".local_runtime", prefix="demo16-") as tmp, \
            disposable_database(prefix="bwd_demo16") as engine:
        settings = Settings(database_url=engine.url.render_as_string(hide_password=False),
                            storage_bucket="bwd-demo16-" + uuid4().hex)
        with local_bucket(build_storage(settings).client, settings):
            run(engine, Path(tmp), settings)
    created.verify_cleanup()
    print("Demo stopped. Disposable database and bucket cleanup verified.")
