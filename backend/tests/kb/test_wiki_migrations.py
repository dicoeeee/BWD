import pytest

from bwd.apps import bootstrap
from bwd.kernel.settings import Settings

pytestmark = pytest.mark.anyio
API = "/api/v1/kb/wiki-migrations"
REVIEWER = {"x-bwd-user": "reviewer"}


async def test_wiki_multibatch_frozen_history_and_conflict(client, repos, kb):
    body = {"product": "alpha", "sample_size": 1}
    assert (await client.post(API + "/batches", json=body)).status_code == 403
    batch = await client.post(API + "/batches", json=body, headers=REVIEWER)
    assert batch.status_code == 202, batch.text
    service = bootstrap.build_migrations(Settings(), kb)
    service.populate(batch.json()["batch_id"])

    async def row(batch_id):
        res = await client.get(API, params={"batch_id": batch_id})
        assert res.status_code == 200, res.text
        return res.json()[0]

    first = await row(batch.json()["batch_id"])
    action = API + "/" + first["migration_id"] + "/decision"
    approve = {"decision": "approve", "expected_blob_sha": None}
    assert (await client.post(action, json=approve)).status_code == 403
    stale = await client.post(
        action, json={**approve, "expected_blob_sha": "0" * 40}, headers=REVIEWER
    )
    assert stale.status_code == 409
    accepted = await client.post(action, json=approve, headers=REVIEWER)
    assert accepted.status_code == 200, accepted.text
    frozen = await row(first["batch_id"])
    assert frozen["review_status"] == "approved" and frozen["source_content_uri"]
    repos.host.commit_candidate_edit(
        frozen["target_repo_id"],
        frozen["target_branch"],
        frozen["target_file_path"],
        frozen["draft_markdown"] + "\n人工修改",
        frozen["last_applied_blob_sha"],
        "edit",
    )
    second = await client.post(API + "/batches", json=body, headers=REVIEWER)
    service.populate(second.json()["batch_id"])
    assert (await row(second.json()["batch_id"]))["review_status"] == "conflict"
    assert await row(first["batch_id"]) == frozen
    summary = (await client.get(API + "/batches/" + first["batch_id"])).json()
    assert summary["status"] == "approved" and summary["sampled_passed"] == 1


async def test_missing_revision_sampling_threshold_and_worker_retry(client, kb, monkeypatch):
    service = bootstrap.build_migrations(Settings(), kb)
    page = service.wiki.get_page("wiki-alpha")
    service.wiki.publish(
        "alpha", "missing", None, "# 未标记版本", "https://wiki.example.invalid/missing"
    )
    service.wiki.publish(
        "alpha", "sample-two", "r1", "# 第二篇", "https://wiki.example.invalid/two"
    )
    monkeypatch.setattr(bootstrap, "build_migrations", lambda *args: service)
    batch = (
        await client.post(
            API + "/batches", json={"product": "alpha", "sample_size": 3}, headers=REVIEWER
        )
    ).json()
    service.populate(batch["batch_id"])
    service.populate(batch["batch_id"])
    rows = (await client.get(API, params={"batch_id": batch["batch_id"]})).json()
    assert len(rows) == 3 and all(r["sampled"] for r in rows)
    missing = next(r for r in rows if r["wiki_revision"] is None)

    def action(r):
        return API + "/" + r["migration_id"] + "/decision"

    assert missing["review_status"] == "pending"
    approve = {"decision": "approve", "expected_blob_sha": None}
    assert (await client.post(action(missing), json=approve, headers=REVIEWER)).status_code == 409
    for invalid in ({"decision": "reject"}, {"decision": "reject", "expected_blob_sha": "invalid"}):
        assert (
            await client.post(action(missing), json=invalid, headers=REVIEWER)
        ).status_code == 422
    for row in rows:
        decision = "reject" if row == missing else "approve"
        res = await client.post(
            action(row), json={**approve, "decision": decision}, headers=REVIEWER
        )
        assert res.status_code == 200, res.text
    gate = (await client.get(API + "/batches/" + batch["batch_id"])).json()
    assert (gate["sampled_checked"], gate["sampled_passed"], gate["status"]) == (
        3,
        2,
        "rejected_below_threshold",
    )
    assert (await client.post(action(rows[0]), json=approve, headers=REVIEWER)).status_code == 409
    service.wiki.publish("alpha", page.page_id, "r2", "# Changed upstream", page.url)
    frozen = (await client.get(API, params={"batch_id": batch["batch_id"]})).json()
    assert (
        next(r for r in frozen if r["wiki_page_id"] == page.page_id)["source_content"]
        == page.raw_content
    )


async def test_git_edit_between_vote_and_compare_and_swap(client, kb, monkeypatch):
    service = bootstrap.build_migrations(Settings(), kb)
    monkeypatch.setattr(bootstrap, "build_migrations", lambda *args: service)
    batch = (
        await client.post(API + "/batches", json={"product": "alpha"}, headers=REVIEWER)
    ).json()
    service.populate(batch["batch_id"])
    row = (await client.get(API, params={"batch_id": batch["batch_id"]})).json()[0]
    commit = service.git.commit_candidate_edit

    def race(repo, branch, path, content, expected, message, **kwargs):
        commit(repo, branch, path, content + "\n人工修订", expected, "human")
        return commit(repo, branch, path, content, expected, message, **kwargs)

    monkeypatch.setattr(service.git, "commit_candidate_edit", race)
    res = await client.post(
        API + "/" + row["migration_id"] + "/decision",
        json={"decision": "approve", "expected_blob_sha": None},
        headers=REVIEWER,
    )
    assert res.status_code == 409 and res.json()["code"] == "GIT_CONFLICT"
    result = (await client.get(API, params={"batch_id": batch["batch_id"]})).json()[0]
    assert result["review_status"] == "conflict" and result["last_applied_commit"] is None


@pytest.mark.parametrize("same_review", [True, False], ids=["lost-own-receipt", "foreign-writer"])
async def test_recover_wiki_target_writer(client, kb, monkeypatch, same_review):
    service = bootstrap.build_migrations(Settings(), kb)
    monkeypatch.setattr(bootstrap, "build_migrations", lambda *args: service)
    batch = (
        await client.post(API + "/batches", json={"product": "alpha"}, headers=REVIEWER)
    ).json()
    batch_id = batch["batch_id"]
    service.populate(batch_id)
    query = {"batch_id": batch_id}
    row = (await client.get(API, params=query)).json()[0]
    commit = kb.git.commit_candidate_edit
    receipts = []

    def lose_receipt(repo, branch, path, content, expected, message, **kwargs):
        receipts.append(
            commit(
                repo,
                branch,
                path,
                content,
                expected,
                message if same_review else "Manual edit",
                **kwargs,
            )
        )
        raise OSError("interrupt after ref update")

    with monkeypatch.context() as interrupted:
        interrupted.setattr(kb.git, "commit_candidate_edit", lose_receipt)
        with pytest.raises(OSError, match="interrupt after ref update"):
            await client.post(
                API + "/" + row["migration_id"] + "/decision",
                json={"decision": "approve", "expected_blob_sha": None},
                headers=REVIEWER,
            )
    pending = (await client.get(API, params=query)).json()[0]
    assert pending["review_status"] == "approved" and pending["last_applied_commit"] is None
    (writer,) = receipts
    head = commit(writer.repo_id, writer.branch, "unrelated.txt", "unrelated", None, "Other file")
    assert head.commit_sha != writer.commit_sha

    service.apply_approved(batch_id)
    service.apply_approved(batch_id)
    result = (await client.get(API, params=query)).json()[0]
    if same_review:
        assert result["last_applied_commit"] == writer.commit_sha
        assert result["last_applied_blob_sha"] == writer.blob_sha
    else:
        assert result["review_status"] == "conflict"
        assert result["last_applied_commit"] is None
    assert kb.git.resolve_commit(writer.repo_id, writer.branch) == head.commit_sha


async def test_identical_reimport_keeps_actual_target_commit(client, kb):
    service = bootstrap.build_migrations(Settings(), kb)

    async def import_and_approve():
        batch = (
            await client.post(API + "/batches", json={"product": "alpha"}, headers=REVIEWER)
        ).json()
        service.populate(batch["batch_id"])
        row = (await client.get(API, params={"batch_id": batch["batch_id"]})).json()[0]
        result = await client.post(
            API + "/" + row["migration_id"] + "/decision",
            json={"decision": "approve", "expected_blob_sha": row["expected_blob_sha"]},
            headers=REVIEWER,
        )
        assert result.status_code == 200, result.text
        return result.json()

    first = await import_and_approve()
    repo, branch = first["target_repo_id"], first["target_branch"]
    other = kb.git.commit_candidate_edit(repo, branch, "other.txt", "unrelated", None, "Other file")
    second = await import_and_approve()
    assert second["batch_id"] != first["batch_id"]
    assert second["last_applied_commit"] == first["last_applied_commit"]
    assert second["last_applied_blob_sha"] == first["last_applied_blob_sha"]
    assert kb.git.resolve_commit(repo, branch) == other.commit_sha
