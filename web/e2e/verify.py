"""Disposable mock services for make web-verify. Reuse the repository's test isolation."""
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener
from uuid import uuid4

from eval_fixtures import REVIEWER, sample
from runtime_resources import created, disposable_database, local_bucket, upgrade
from seed_demo import check_config, seed as seed_demo
from rework_fixture import prepare as seed_rework

from bwd.apps.bootstrap import build_eval_service, build_storage
from bwd.kernel.settings import ROOT, Settings
from samples import add_samples
from kb_samples import add_kb_samples
from workbench_samples import add_trends

WEB = ROOT / "web"
HOST = "127.0.0.1"


@contextmanager
def child(*command, **kwargs):
    process = subprocess.Popen(command, start_new_session=True, **kwargs)
    try:
        yield process
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()


def wait_for(process, url):
    http = build_opener(ProxyHandler({}))
    for _ in range(300):
        if process.poll() is not None:
            raise RuntimeError(f"Server exited before {url} was ready")
        try:
            with http.open(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError):
            time.sleep(0.1)
    raise RuntimeError(f"Server unavailable: {url}")


def verify(settings, work, samples, center, pattern="16-web-eval-release"):
    with ExitStack() as stack:
        ports = {}
        for name in ("API", "WEB"):
            sock = stack.enter_context(socket.socket())
            sock.bind((HOST, int(os.environ.get(f"BWD_{name}_PORT") or 0)))
            ports[name] = sock.getsockname()[1]
        print(f"Isolated {settings.pg_database} / {settings.storage_bucket} / {ports}")
        env = dict(os.environ, BWD_DATABASE_URL=settings.postgres_dsn,
                   BWD_API_PORT=str(ports["API"]), BWD_WEB_PORT=str(ports["WEB"]),
                   BWD_API_HOST=HOST, BWD_WEB_HOST=HOST,
                   BWD_STORAGE_BUCKET=settings.storage_bucket,
                   BWD_DEMO_GIT_DIR=str(settings.demo_git_dir),
                   BWD_PLATFORM_A_STATE_FILE=str(settings.platform_state_path),
                   BWD_EVAL_BUNDLE_DIR=str(settings.eval_bundle_dir),
                   BWD_SEED_PROFILE="multi", BWD_LOG_LEVEL="WARNING", BWD_DISCUSSION_MODE="stub",
                   BWD_DISCUSSION_QUEUE=settings.pg_database, BWD_DISCUSSION_DIR=str(work / "discussions"))
    # Release tests intentionally change authoritative live baselines and need fresh history.
    entry = ["-m", "bwd.apps.api.main"] if center else [WEB / "e2e/wiki_peer.py", samples["KB_TEST_RETRY"]]
    selector = ("--grep", pattern) if center else ("--grep-invert", "16-web-eval-release|20-rework|20 ·")
    with child(sys.executable, "-u", *entry,
               cwd=ROOT / "backend", env=env) as api:
        wait_for(api, f"http://{HOST}:{ports['API']}/readyz")
        with ExitStack() as background:
            if not center or pattern=="20 ·":
                worker_log = background.enter_context((work / "discussion-worker.log").open("w"))
                background.enter_context(child(sys.executable,"-m","celery","-A","bwd.apps.worker.main:app",
                    "worker","--pool=solo","--concurrency=1","--without-gossip","--without-mingle",
                    "--hostname",settings.pg_database+"@%h","-Q",settings.pg_database,
                    cwd=ROOT / "backend",env=env,stdout=worker_log,stderr=subprocess.STDOUT))
            preview = background.enter_context(child(WEB / "node_modules/.bin/vite", "preview", cwd=WEB, env=env))
            wait_for(preview, f"http://{HOST}:{ports['WEB']}/readyz")
            with child(WEB / "node_modules/.bin/playwright", "test", "--output",
                       work / "results", *selector, cwd=WEB, env={**env, **samples}) as tests:
                if tests.wait():
                    raise SystemExit(tests.returncode)


def stop(signum, _frame):
    raise SystemExit(128 + signum)


def seed(settings, reset):
    """Seed a product-scoped shared pitfall in the disposable Git history only."""
    fixtures = shutil.copytree(settings.fixtures_dir, settings.demo_git_dir.parent / "fixtures")
    pitfall = fixtures / "kb_repos/bwd-kb-shared/pitfalls/PIT-0005.md"
    pitfall.write_text(pitfall.read_text().replace(
        "access_scope: internal-public", "access_scope: product:alpha"
    ))
    seed_demo(settings.model_copy(update={"fixtures_dir": fixtures}), reset)


def partial_edit_fixture(engine, storage, settings):
    """Model a missing input only in this verification run's disposable bucket."""
    if not settings.storage_bucket.startswith("bwd-web-") or not engine.url.database.startswith("bwd_web_"):
        raise ValueError("Expected isolated resources")
    service = build_eval_service(settings, engine, storage)
    uri = storage.put_bytes("web/missing-input", uuid4().bytes)
    draft = sample("partial-b", is_must_pass=False, problem_input_uri=uri)
    saved = service.upsert_sample(draft, actor=REVIEWER)
    storage.client.remove_object(settings.storage_bucket, urlsplit(saved.problem_input_uri).path.lstrip("/"))
    service.upsert_sample(sample("partial-a", is_must_pass=False), actor=REVIEWER)


def run_group(center, pattern="16-web-eval-release"):
    try:
        with TemporaryDirectory(dir=ROOT / ".local_runtime", prefix="web-") as tmp, \
                disposable_database(prefix="bwd_web") as engine:
            work = Path(tmp)
            settings = Settings(
                pg_database=engine.url.database,
                database_url=engine.url.render_as_string(hide_password=False),
                storage_bucket=f"bwd-web-{uuid4().hex}", demo_git_dir=work / "git",
                eval_bundle_dir=work / "bundles", platform_a_state_file=work / "platform.json",
                seed_profile="multi",
            )
            check_config(settings)
            if settings.adapter_modes["auth"] != "mock_header":
                raise ValueError("Web verification requires local mock authentication")
            storage = build_storage(settings)
            with local_bucket(storage.client, settings):
                upgrade(engine)
                if center:
                    seed_demo(settings, False)
                    if pattern=="20 ·":
                        seed_rework(settings)
                    else:
                        partial_edit_fixture(engine, storage, settings)
                    verify(settings, work, {}, True, pattern)
                    return
                seed(settings, False)
                add_samples(engine, storage, settings)
                add_trends(engine, settings)
                verify(settings, work, add_kb_samples(engine, settings), False)
    finally:
        created.verify_cleanup()
        print("Temporary services stopped. Database and bucket cleanup verified.")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    run_group(True, "16-web-eval-release-plan")
    run_group(True, "16-web-eval-release-concurrency")
    run_group(True, "16-web-eval-release(?!-concurrency|-plan)")
    run_group(False)
    run_group(True,"20 ·")
