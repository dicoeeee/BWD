"""HTTP acceptance against a seeded disposable PostgreSQL/MinIO/bare-Git environment."""

import json
import socket
import subprocess
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Thread
from time import monotonic, sleep

import httpx
import uvicorn
from sqlalchemy import update
from sqlalchemy.orm import Session

from bwd.apps import bootstrap
from bwd.apps.api.main import create_app
from bwd.apps.worker import main as worker
from bwd.kernel.models.kb import KbUsageLog
from bwd.kernel.settings import ROOT, Settings


@contextmanager
def serve(settings):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(create_app(settings), log_level="error", log_config=None)
        )
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            until = monotonic() + 10
            while not server.started and thread.is_alive() and monotonic() < until:
                sleep(0.01)
            assert server.started
            yield f"http://127.0.0.1:{listener.getsockname()[1]}/api/v1/kb/"
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()


def test_seeded_http_smoke(demo_targets, tmp_path, monkeypatch):
    monkeypatch.setenv("BWD_DEMO_GIT_DIR", str(tmp_path / "repos"))
    seed = subprocess.run(["make", "seed"], cwd=ROOT, capture_output=True, text=True, check=True)
    print(seed.stdout.strip())
    settings = Settings()
    kb = bootstrap.build_kb(settings, engine=demo_targets[0])
    monkeypatch.setattr(bootstrap, "build_kb", lambda config: kb)
    monkeypatch.setattr(worker, "wiki_service", lambda: bootstrap.build_migrations(settings, kb))
    ctx = {"product": "alpha", "run_id": "http-smoke", "failure_object_key": "compiler"}
    reviewer = {"x-bwd-user": "reviewer"}
    with (
        serve(settings) as base,
        httpx.Client(base_url=base, trust_env=False, headers={"x-bwd-user": "alpha"}) as client,
    ):

        def call(method, path, status=200, **kwargs):
            response = client.request(method, path, **kwargs)
            data = response.json()
            print(
                f"{method} {path} -> {response.status_code} " + json.dumps(data, ensure_ascii=False)
            )
            assert response.status_code == status, response.text
            return data

        for tool, args in [
            ("ls", {"dir": "cases/build/toolchain"}),
            ("grep", {"pattern": "release version"}),
            ("read", {"node_ref": "bwd-kb-alpha:CASE-0001"}),
            ("search", {"query": "release version 17 not supported"}),
            ("graph", {"node_ref": "bwd-kb-alpha:CASE-0001"}),
            ("wiki_search", {"query": "Java"}),
        ]:
            call("POST", "tools/" + tool, json={**ctx, **args})
        denied = call("POST", "tools/wiki_search", 429, json={**ctx, "query": "Java"})
        assert denied["code"] == "KB_BUDGET_EXHAUSTED"
        call("POST", "tools/read", json={**ctx, "wiki_page_id": "wiki-alpha"})
        call(
            "POST",
            "tools/graph",
            403,
            json={**ctx, "project": "payments", "node_ref": "shared:CASE-0001"},
        )
        call("POST", "tools/read", 404, json={**ctx, "node_ref": "bwd-kb-beta:CASE-0001"})
        with Session(kb.engine) as db, db.begin():
            db.execute(
                update(KbUsageLog)
                .where(KbUsageLog.run_id == ctx["run_id"])
                .values(budget_started_at=datetime.now(UTC) - timedelta(seconds=61))
            )
        assert call("POST", "tools/ls", 408, json=ctx)["code"] == "KB_DEADLINE_EXCEEDED"
        call("POST", "search", json={"product": "alpha", "query": "Java"})
        batch = call(
            "POST", "wiki-migrations/batches", 202, json={"product": "alpha"}, headers=reviewer
        )
        # Invoke the registered worker entry against the same isolated DB and object bucket.
        worker.import_wiki_batch.apply(args=[batch["batch_id"]], throw=True)
        path = "wiki-migrations/batches/" + batch["batch_id"]
        assert call("GET", path)["status"] == "pending_sampling"
        row = call("GET", "wiki-migrations", params={"batch_id": batch["batch_id"]})[0]
        action = "wiki-migrations/" + row["migration_id"] + "/decision"
        approve = {"decision": "approve", "expected_blob_sha": None}
        call("POST", action, 403, json=approve)
        call("POST", action, 409, json={**approve, "expected_blob_sha": "0" * 40}, headers=reviewer)
        call("POST", action, json=approve, headers=reviewer)
        assert call("GET", path)["status"] == "approved"
    benchmark = subprocess.run(
        ["make", "kb-benchmark"], cwd=ROOT, capture_output=True, text=True, check=True
    )
    print(benchmark.stdout.strip())
    assert benchmark.stdout.count("P95_ms=") == 3
