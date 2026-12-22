from rework11_fixtures import reviewer, s8_repos
from s8_fixtures import checked, manual
from sqlalchemy import update
from sqlalchemy.orm import Session
from workbench_fixtures import API, WEEK, card, task

from bwd.apps import bootstrap
from bwd.apps.worker.main import run_discussion
from bwd.kernel.models import KbSnapshot, WorkbenchDiscussionTurn
from bwd.kernel.settings import Settings

__all__ = ["reviewer", "s8_repos"]


def test_formal_diff_history_and_retry_follow_the_frozen_knowledge_grants(
    reviewer, s8_repos, engine, board, monkeypatch, tmp_path
):
    monkeypatch.setattr(run_discussion, "apply_async", lambda *args, **kwargs: None)
    cfg = Settings(discussion_dir=tmp_path)
    kb = bootstrap.build_kb(cfg, engine=engine)
    runner = bootstrap.build_discussion_runner(cfg, engine=engine)

    def publish():
        snapshot = kb.build(s8_repos.heads)
        with Session(engine) as db, db.begin():
            db.execute(update(KbSnapshot).values(is_active_release=False))
            db.get_one(KbSnapshot, snapshot.snapshot_id).is_active_release = True
        return snapshot.snapshot_id

    initial = publish()
    with Session(engine) as db, db.begin():
        task(db, "revision-source")
    board.run_week(WEEK)
    with Session(engine) as db:
        evidence = card(db, "revision-source").card_id
    p = checked(manual(reviewer, s8_repos, evidence_card_ids=[evidence]))
    scope = {"skill_id": p["skill_id"]}
    chat = API + "/discussions/proposal/" + p["proposal_id"]

    def draft(client_id, snapshot):
        page = checked(reviewer.get(chat, params=scope))
        turn = checked(
            reviewer.post(
                chat + "/turns",
                params=scope,
                json={
                    "kind": "draft",
                    "text": "结合案例只修改当前文件",
                    "client_id": client_id,
                    "expected_version": page["evidence_version"],
                    "knowledge": [
                        {
                            "snapshot_id": snapshot,
                            "node_ref": "bwd-kb-alpha:CASE-0001",
                            "product": "alpha",
                            "project": "core",
                        }
                    ],
                },
            )
        )
        runner.run(checked(reviewer.get(chat, params=scope))["discussion_id"])
        path = API + "/drafts/" + turn["turn_id"]
        return path, checked(reviewer.get(path, params=scope))["expected"]

    old, original = draft("one", initial)
    s8_repos.change("bwd-kb-alpha", "CASE-0001", title="修订后的样例标题")
    s8_repos.commit("bwd-kb-alpha")
    fresh = publish()
    assert checked(reviewer.get(old, params=scope))["turn"]["diff"]
    refused = reviewer.post(old + "/apply", params=scope, json=original)
    assert refused.status_code == 409 and "知识" in refused.text
    old_again, old_again_body = draft("new-turn-still-quoting-old-knowledge", initial)
    assert reviewer.post(old_again + "/apply", params=scope, json=old_again_body).status_code == 409
    path, body = draft("two", fresh)
    fresh_turn = checked(reviewer.get(path, params=scope))["turn"]
    assert fresh_turn["continuity"] in ("new", "rebuilt")
    with Session(engine) as db:
        ctx = db.get_one(WorkbenchDiscussionTurn, fresh_turn["turn_id"]).context
        assert set(ctx["parents"]).isdisjoint({old.rsplit("/", 1)[1], old_again.rsplit("/", 1)[1]})
        assert {item["snapshot_id"] for item in ctx["prompt_knowledge"]} == {fresh}
    rev = checked(reviewer.post(path + "/apply", params=scope, json=body))
    assert rev["revision"] == 2
    s8_repos.change("bwd-kb-alpha", "PIT-0001", ai_access=False)
    s8_repos.commit("bwd-kb-alpha")
    publish()
    assert not any(
        item["proposal_id"] == p["proposal_id"]
        for item in checked(reviewer.get(API + "/proposals", params=scope))
    )
    assert (
        reviewer.get(
            API + "/proposals/" + p["proposal_id"] + "/revisions", params=scope
        ).status_code
        == 404
    )
    assert reviewer.get(path, params=scope).status_code == 404
    assert reviewer.post(path + "/apply", params=scope, json=body).status_code == 404


def test_unreadable_later_constraint_cannot_be_bypassed(
    reviewer, s8_repos, engine, board, monkeypatch, tmp_path
):
    from s8_fixtures import review

    monkeypatch.setattr(run_discussion, "apply_async", lambda *a, **kw: None)
    cfg = Settings(discussion_dir=tmp_path)
    runner = bootstrap.build_discussion_runner(cfg, engine=engine)
    kb = bootstrap.build_kb(cfg, engine=engine)

    def publish():
        s = kb.build(s8_repos.heads)
        with Session(engine) as db, db.begin():
            db.execute(update(KbSnapshot).values(is_active_release=False))
            db.get_one(KbSnapshot, s.snapshot_id).is_active_release = True
        return s.snapshot_id

    pin = publish()
    with Session(engine) as db, db.begin():
        task(db, "hidden-condition")
    board.run_week(WEEK)
    with Session(engine) as db:
        evidence = card(db, "hidden-condition").card_id
    p = checked(manual(reviewer, s8_repos, evidence_card_ids=[evidence]))
    scope = {"skill_id": p["skill_id"]}
    chat = API + "/discussions/proposal/" + p["proposal_id"]

    def send(kind, key, text, knowledge=()):
        version = checked(reviewer.get(chat, params=scope))["evidence_version"]
        t = checked(
            reviewer.post(
                chat + "/turns",
                params=scope,
                json={
                    "kind": kind,
                    "text": text,
                    "client_id": key,
                    "knowledge": list(knowledge),
                    "expected_version": version,
                },
            )
        )
        runner.run(checked(reviewer.get(chat, params=scope))["discussion_id"])
        return API + "/drafts/" + t["turn_id"]

    first = send("draft", "v1", "按现有约束核对")
    old = checked(reviewer.get(first, params=scope))
    checked(reviewer.post(first + "/apply", params=scope, json=old["expected"]))
    current = checked(reviewer.get(API + "/proposals", params=scope))[0]
    second = send("draft", "v2", "另一种改法")
    old = checked(reviewer.get(second, params=scope))
    send(
        "constraint",
        "private",
        "受限条件代号 XYZ",
        [
            {
                "snapshot_id": pin,
                "node_ref": "bwd-kb-alpha:CASE-0001",
                "product": "alpha",
                "project": "core",
            }
        ],
    )
    s8_repos.change("bwd-kb-alpha", "CASE-0001", ai_access=False)
    s8_repos.commit("bwd-kb-alpha")
    publish()
    assert "XYZ" not in str(checked(reviewer.get(chat, params=scope)))
    third = send("draft", "missing-constraint", "基于可见材料重提")
    for response in [
        reviewer.post(second + "/apply", params=scope, json=old["expected"]),
        review(reviewer, current),
        reviewer.post(
            third + "/apply",
            params=scope,
            json=checked(reviewer.get(third, params=scope))["expected"],
        ),
    ]:
        assert (
            response.status_code == 409
            and "XYZ" not in response.text
            and "CASE-" not in response.text
        )
