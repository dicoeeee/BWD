import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from bwd.kernel.models.kb import KbUsageLog

pytestmark = pytest.mark.anyio
TOOLS = "/api/v1/kb/tools/"
CTX = {"product": "alpha", "run_id": "round-1", "failure_object_key": "compile"}


async def test_shared_budget_and_page_accounting(client, kb, repos, engine):
    snap = kb.build(repos.heads).snapshot_id
    ctx = {**CTX, "snapshot_id": snap}
    many = {"x-bwd-user": "reviewer"}
    unscoped = {k: v for k, v in ctx.items() if k != "product"}
    assert (await client.post(TOOLS + "ls", json=unscoped, headers=many)).status_code == 422
    for tool, args in [
        ("grep", {"pattern": "title:", "limit": 1}),
        ("grep", {"pattern": "title:", "offset": 1, "limit": 1}),
        ("wiki_search", {"query": "Java"}),
    ]:
        res = await client.post(TOOLS + tool, json={**ctx, **args})
        assert res.status_code == 200, res.text
    denied = await client.post(TOOLS + "search", json={**ctx, "query": "Java"})
    assert denied.status_code == 429
    assert denied.json()["code"] == "KB_BUDGET_EXHAUSTED"
    assert set(denied.json()) == {"code", "message", "detail", "request_id"}
    for target in [
        {"node_ref": "shared:CASE-0001"},
        {"node_ref": "bwd-kb-alpha:CASE-0001"},
        {"wiki_page_id": "wiki-alpha"},
    ]:
        res = await client.post(TOOLS + "read", json={**ctx, **target})
        assert res.status_code == 200, res.text
        assert res.json()["snapshot_id"] == (None if "wiki_page_id" in target else snap)
    assert (
        await client.post(TOOLS + "read", json={**ctx, "wiki_page_id": "wiki-alpha"})
    ).status_code == 429
    other = {**ctx, "failure_object_key": "link", "query": "Java"}
    statuses = await asyncio.gather(*(client.post(TOOLS + "search", json=other) for _ in range(6)))
    assert sorted(r.status_code for r in statuses) == [200] * 3 + [429] * 3
    with Session(engine) as db, db.begin():
        logs = db.scalars(
            select(KbUsageLog).where(KbUsageLog.failure_object_key == "compile")
        ).all()
        assert len(logs) == 6 and len({log.budget_started_at for log in logs}) == 1
        db.execute(
            update(KbUsageLog)
            .where(KbUsageLog.failure_object_key == "compile")
            .values(budget_started_at=datetime.now(UTC) - timedelta(seconds=61))
        )
    expired = await client.post(TOOLS + "ls", json=ctx)
    assert expired.status_code == 408 and expired.json()["code"] == "KB_DEADLINE_EXCEEDED"
    other_read = {**ctx, "failure_object_key": "link", "wiki_page_id": "wiki-alpha"}
    for expected in (200, 200, 200, 429):
        assert (await client.post(TOOLS + "read", json=other_read)).status_code == expected


async def test_wiki_only_without_snapshot(client, engine):
    for tool, args in [
        ("wiki_search", {"query": "Java"}),
        ("read", {"wiki_page_id": "wiki-alpha"}),
    ]:
        result = await client.post(TOOLS + tool, json={**CTX, **args})
        assert result.status_code == 200 and result.json()["snapshot_id"] is None
    for args in [{"wiki_page_id": "wiki-beta"}, {"wiki_page_id": "wiki-beta", "product": "beta"}]:
        assert (await client.post(TOOLS + "read", json={**CTX, **args})).status_code in (403, 404)
    with Session(engine) as db:
        logs = db.scalars(select(KbUsageLog)).all()
        assert len(logs) == 2
        assert all(r.case_source_id == "corp-wiki" and r.snapshot_id is None for r in logs)


async def test_body_heavy_grep_consumes_doc_budget_and_keeps_offsets(client, kb, repos):
    path = repos.file("bwd-kb-alpha", "CASE-0001")
    path.write_text(
        path.read_text()
        + "\n"
        + "甲" * 400
        + "\nMARK重"
        + "错" * 500
        + "\n"
        + "乙" * 400
        + "\nMARK次\n"
    )
    snap = kb.build({"bwd-kb-alpha": repos.commit("bwd-kb-alpha")}).snapshot_id
    ctx = {**CTX, "snapshot_id": snap}
    res = await client.post(TOOLS + "grep", json={**ctx, "pattern": "MARK", "limit": 1})
    data = res.json()
    assert res.status_code == 200 and len(res.content) <= 1500 and data["next_offset"] == 1
    assert data["items"][0]["line"].startswith("MARK")
    for _ in range(2):
        assert (
            await client.post(TOOLS + "read", json={**ctx, "wiki_page_id": "wiki-alpha"})
        ).status_code == 200
    assert (
        await client.post(TOOLS + "read", json={**ctx, "wiki_page_id": "wiki-alpha"})
    ).status_code == 429


async def test_hidden_frontmatter_ref_is_not_a_grep_or_read_backdoor(client, kb, repos):
    repos.change("bwd-kb-alpha", "PIT-0001", ai_access=False)
    snap = kb.build({"bwd-kb-alpha": repos.commit("bwd-kb-alpha")}).snapshot_id
    ctx = {**CTX, "snapshot_id": snap}
    read = await client.post(TOOLS + "read", json={**ctx, "node_ref": "bwd-kb-alpha:CASE-0001"})
    assert "PIT-0001" not in read.json()["rendered_markdown"]
    res = await client.post(
        TOOLS + "grep", json={**ctx, "dir": "cases/build/toolchain", "pattern": "PIT-0001"}
    )
    assert all(i["node_ref"] != "bwd-kb-alpha:CASE-0001" for i in res.json()["items"])


@pytest.mark.parametrize("first_call", [True, False], ids=["first-wiki-read", "later-bwd-read"])
async def test_over_deadline_read_rolls_back_usage(
    client, kb, repos, engine, monkeypatch, first_call
):
    from bwd.domains.kb._internal import budget

    start = datetime(2026, 12, 7, tzinfo=UTC)
    monkeypatch.setattr(budget, "clock", lambda db: start)
    wiki = {**CTX, "wiki_page_id": "wiki-alpha"}
    if first_call:
        target = wiki
    else:
        assert (await client.post(TOOLS + "read", json=wiki)).status_code == 200
        target = {
            **CTX,
            "snapshot_id": kb.build(repos.heads).snapshot_id,
            "node_ref": "shared:CASE-0001",
        }

    entry = start if first_call else start + timedelta(seconds=59)
    times = iter([entry, start + timedelta(seconds=60)])
    monkeypatch.setattr(budget, "clock", lambda db: next(times))
    denied = await client.post(TOOLS + "read", json=target)
    assert denied.status_code == 408 and denied.json()["code"] == "KB_DEADLINE_EXCEEDED"

    def reads():
        with Session(engine) as db:
            return db.execute(
                select(
                    KbUsageLog.budget_started_at,
                    KbUsageLog.read_node_ids,
                    KbUsageLog.counted_as_doc_read,
                ).where(
                    KbUsageLog.run_id == CTX["run_id"],
                    KbUsageLog.failure_object_key == CTX["failure_object_key"],
                )
            ).all()

    assert reads() == ([] if first_call else [(start, ["wiki-alpha"], True)])
    retry_time = start + timedelta(seconds=61)
    monkeypatch.setattr(budget, "clock", lambda db: retry_time)
    again = await client.post(TOOLS + "read", json=wiki)
    if first_call:
        assert again.status_code == 200
        assert reads() == [(retry_time, ["wiki-alpha"], True)]
    else:
        assert again.status_code == 408
        assert reads() == [(start, ["wiki-alpha"], True)]
