from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from workbench_fixtures import classification, task

from bwd.apps import bootstrap
from bwd.apps.api.main import create_app
from bwd.apps.worker import main as worker
from bwd.kernel.models.collector import (
    HealingRound,
    HealingTask,
    RoundAttempt,
    RoundClassification,
    SyncCursor,
)

AUDIT = "/api/v1/audit/tasks"
SYNC = "/api/v1/collector/sync/ba"
ALPHA = {"x-bwd-user": "alpha"}
REVIEWER = {"x-bwd-user": "reviewer"}


@pytest.mark.anyio
async def test_report_preview_can_read_legacy_evidence_only_for_its_own_round(
    client, collector, engine
):
    collector.sync_ba()
    with Session(engine) as db, db.begin():
        row = db.get_one(HealingRound, ("demo-beta", 1))
        row.parsed_report_sections = None
        other = db.get_one(HealingRound, ("demo-alpha", 1)).artifacts_uris["report"]
    url = AUDIT + "/demo-beta?round_no=1&artifact=report"
    body = (await client.get(url, headers=REVIEWER)).json()
    report = body["artifact_preview"]["report"]
    assert "ERR_PNPM_LOCKFILE_BREAKING_CHANGE" in report["sections"]["2"]
    assert "package.json" in report["sections"]["4"]
    assert "build/dependency-resolution" in report["primary_categories"]
    with Session(engine) as db, db.begin():
        row = db.get_one(HealingRound, ("demo-beta", 1))
        assert row.parsed_report_sections is None
        row.artifacts_uris = row.artifacts_uris | {"report": other}
    assert (await client.get(url, headers=REVIEWER)).json()["artifact_preview"]["report"] is None


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(collector, monkeypatch):
    monkeypatch.setattr(bootstrap, "build_collector", lambda settings, *, engine: collector)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def assert_error(response, status):
    assert response.status_code == status
    assert set(response.json()) == {"code", "message", "detail", "request_id"}
    assert response.json()["request_id"] == response.headers["X-Request-ID"]


@pytest.mark.anyio
async def test_scoping_applies_before_pagination_detail_and_preview(
    client, collector, storage, engine
):
    collector.sync_ba()
    with Session(engine) as db:
        # Only the product matches for one task, only the project for the other.
        db.get(HealingTask, "manual-beta").product_id = "alpha"
        db.get(HealingTask, "replaced-beta").project_id = "core"
        db.commit()
    response = await client.get(AUDIT, headers=ALPHA)
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert [row["healing_task_id"] for row in response.json()["items"]] == ["demo-alpha"]
    for key in ("demo-beta", "manual-beta", "replaced-beta", "missing"):
        assert_error(
            await client.get(f"{AUDIT}/{key}?round_no=1&artifact=report", headers=ALPHA), 404
        )
    assert not storage.reads
    for path in (AUDIT, AUDIT + "/demo-alpha"):
        assert_error(await client.get(path), 403)
        assert_error(await client.get(path, headers={"x-bwd-user": "unknown"}), 403)
        assert_error(await client.get(path + "?product_id=beta", headers=ALPHA), 403)
        assert_error(await client.get(path + "?project_id=web", headers=ALPHA), 403)
        assert_error(await client.get(path + "?allowed_products=beta", headers=ALPHA), 422)
    assert_error(await client.get(AUDIT + "/demo-alpha?product_id=beta", headers=REVIEWER), 404)
    response = await client.get(AUDIT + "/demo-alpha?round_no=1&artifact=report", headers=ALPHA)
    assert response.status_code == 200
    body = response.json()
    assert body["task"]["product_id"] == "alpha"
    assert len(body["rounds"]) == 2 and body["rounds"][1]["report_missing"]
    assert body["attempts"][0]["invocation_id"] == "demo-alpha-1"
    assert body["classifications"][0]["primary_category"] == "build/toolchain"
    assert body["mr_backfill"] is body["attribution_card"] is None
    assert "处理结论" in body["artifact_preview"]["text"]
    assert "ba://" not in response.text
    assert_error(await client.get(AUDIT + "/demo-alpha?artifact=s3://private", headers=ALPHA), 404)
    assert len(storage.reads) == 1


@pytest.mark.anyio
async def test_scoped_list_filters_and_stable_order(client, collector, engine):
    collector.sync_ba()
    with Session(engine) as db:
        beta = db.get(HealingTask, "demo-beta")
        beta.release_id = "rel-1"
        beta.signal_tags = ["SINGLE_ROUND_CLEAN_PASS"]
        db.commit()
    params = dict(
        product_id="beta",
        project_id="web",
        release_id="rel-1",
        case_source_type="unqueried",
        outer_final_status="success",
        signal_tag="SINGLE_ROUND_CLEAN_PASS",
        primary_category="build/dependency-resolution",
        date_from="2026-11-12",
        date_to="2026-11-12",
    )
    response = await client.get(AUDIT, headers=REVIEWER, params=params)
    assert response.status_code == 200 and response.json()["total"] == 1
    assert response.json()["items"][0]["healing_task_id"] == "demo-beta"
    for key, other in {
        "product_id": "alpha",
        "project_id": "core",
        "release_id": "other",
        "case_source_type": "corp_wiki",
        "outer_final_status": "skip",
        "signal_tag": "OTHER",
        "primary_category": "build/toolchain",
        "date_to": "2026-11-12T00:00:00Z",
    }.items():
        filtered = await client.get(AUDIT, headers=REVIEWER, params={**params, key: other})
        assert filtered.json()["total"] == 0
    page = (await client.get(AUDIT + "?product_id=beta&limit=1&offset=1", headers=REVIEWER)).json()
    assert page["total"] == 3 and page["items"][0]["healing_task_id"] == "manual-beta"
    assert_error(await client.get(AUDIT + "?limit=201", headers=REVIEWER), 422)
    assert_error(
        await client.get(AUDIT + "?date_to=2026-11-01&date_from=2026-11-12", headers=REVIEWER), 422
    )


@pytest.mark.anyio
async def test_global_trigger_is_reviewer_only_with_no_caller_control(
    client, collector, monkeypatch
):
    monkeypatch.setattr(worker, "get_collector", lambda: collector)
    monkeypatch.setitem(worker.app.conf, "task_always_eager", True)
    assert_error(await client.post(SYNC), 403)
    assert_error(await client.post(SYNC, headers={**ALPHA, "is_bwd_reviewer": "true"}), 403)
    assert_error(await client.post(SYNC, headers=ALPHA, json={"is_bwd_reviewer": True}), 403)
    assert_error(await client.post(SYNC, headers=[*ALPHA.items(), *REVIEWER.items()]), 403)
    assert_error(await client.post(SYNC + "?cursor=unsafe", headers=REVIEWER), 422)
    assert_error(await client.post(SYNC, headers=REVIEWER, json={"limit": 4}), 422)
    assert (await client.get(AUDIT, headers=REVIEWER)).json()["total"] == 0
    response = await client.post(SYNC, headers=REVIEWER)
    assert response.status_code == 202 and response.json() == {"status": "accepted"}
    assert (await client.get(AUDIT, headers=REVIEWER)).json()["total"] == 5


def test_celery_periodic_task_serializes_overlapping_triggers(collector, ba, engine, monkeypatch):
    job = "collector.sync_ba"
    assert any(e["task"] == job for e in worker.app.conf.beat_schedule.values())
    task = worker.app.tasks[job]
    monkeypatch.setattr(worker, "get_collector", lambda: collector)
    arrived, release = Event(), Event()
    original = ba.list_updated_tasks

    def pause(*args, **kwargs):
        arrived.set()
        assert release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(ba, "list_updated_tasks", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(task.apply, throw=True)
        try:
            assert arrived.wait(10)
            assert task.apply(throw=True).result == 0
        finally:
            release.set()
        assert first.result().result == 5
    assert task.apply(throw=True).result == 0
    with Session(engine) as db:
        for model, count in (
            (HealingTask, 5),
            (HealingRound, 6),
            (RoundAttempt, 5),
            (RoundClassification, 5),
            (SyncCursor, 1),
        ):
            assert db.scalar(select(func.count()).select_from(model)) == count


def test_celery_retries_a_transient_fetch_failure(collector, ba, monkeypatch, caplog):
    monkeypatch.setattr(worker, "get_collector", lambda: collector)
    original = ba.fetch_artifact_bytes
    failed = []

    def fail_once(ref):
        if not failed:
            failed.append(ref)
            raise ConnectionError("private BA token")
        return original(ref)

    monkeypatch.setattr(ba, "fetch_artifact_bytes", fail_once)
    assert worker.app.tasks["collector.sync_ba"].apply().get() == 5
    assert failed and "private BA token" not in caplog.text


@pytest.mark.anyio
async def test_reviewer_mr_backfill_queues_job_and_serves_archived_diff(
    client, collector, monkeypatch
):
    path = "/api/v1/collector/sync/mr-backfill"
    collector.sync_ba()
    monkeypatch.setattr(worker, "get_collector", lambda: collector)
    monkeypatch.setitem(worker.app.conf, "task_always_eager", True)
    assert_error(await client.post(path, headers=ALPHA), 403)
    assert_error(await client.post(path + "?repo_id=other", headers=REVIEWER), 422)
    assert_error(await client.post(path, headers=REVIEWER, json={"mr_iid": "1"}), 422)
    for _ in range(2):
        response = await client.post(path, headers=REVIEWER)
        assert response.status_code == 202 and response.json() == {"status": "accepted"}
    response = await client.get(AUDIT + "/demo-alpha?artifact=human_net_diff", headers=ALPHA)
    assert response.status_code == 200
    assert "testRelease" in response.json()["artifact_preview"]["text"]


@pytest.fixture
def drilldown(engine, monkeypatch):
    # Both real routes must read the same isolated database.
    monkeypatch.setenv("BWD_DATABASE_URL", engine.url.render_as_string(hide_password=False))
    with TestClient(create_app(), headers=ALPHA) as http:

        def read(category, *, limit=10, offset=0):
            filters = {"primary_category": category, "release_id": "rel-002"}
            weekly = http.get(
                "/api/v1/workbench/overview/weekly", params={**filters, "week_key": "2026-W46"}
            )
            page = http.get(
                AUDIT,
                params={
                    **filters,
                    "skill_id": "ci-self-healing",
                    "date_from": "2026-11-09",
                    "date_to": "2026-11-15",
                    "limit": limit,
                    "offset": offset,
                },
            )
            assert weekly.status_code == page.status_code == 200
            count = weekly.json()["task_count"]
            assert page.json()["total"] == count
            return count, [row["healing_task_id"] for row in page.json()["items"]]

        yield read


def test_drilldown_unknown_before_paging(engine, drilldown):
    with Session(engine) as db, db.begin():
        for i, label in enumerate([None, "", "分类待定", " \t　", " 分类待定 ", None]):
            key = f"pending-{i}"
            task(db, key, category=None, days=-14 + i, release="rel-002")
            if label is not None:
                classification(db, key, 1, 1, label)
        task(db, "newer", category="known", days=-8, release="rel-002")
        task(db, "other-week", category=None, days=-7, release="rel-002")
        task(db, "other-release", category=None, days=-12)
        task(db, "invisible", category=None, days=-13, release="rel-002", project="secret")
    for offset in (0, 2, 4, 6):
        assert drilldown("分类待定", limit=2, offset=offset) == (
            6,
            [f"pending-{i}" for i in reversed(range(6))][offset : offset + 2],
        )


@pytest.mark.parametrize(
    ("category", "expected"),
    [("old", []), ("secondary", []), ("分类待定", []), ("winner", ["changed", "fallback"])],
)
def test_drilldown_only_latest_valid_primary(engine, drilldown, category, expected):
    with Session(engine) as db, db.begin():
        for key in ("changed", "fallback"):
            task(db, key, category=None, rounds=3, days=-12, release="rel-002")
            classification(db, key, 1, 1, "old")
            classification(db, key, 3, 1, "分类待定")
            classification(db, key, 3, 2, " ")
            n = 3 if key == "changed" else 2
            classification(db, key, n, 4, "secondary")
            classification(db, key, n, 3, "\u00a0winner\t")
    assert drilldown(category) == (len(expected), expected)
