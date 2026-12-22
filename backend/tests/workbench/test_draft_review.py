from rework11_fixtures import reviewer, s8_repos
from s8_fixtures import checked, manual, review, verify
from workbench_fixtures import API

from bwd.apps import bootstrap
from bwd.apps.worker.main import run_discussion
from bwd.kernel.settings import Settings

__all__ = ["reviewer", "s8_repos"]


def test_select_draft_compares_versions_checks_constraints_and_preserves_receipts(
    reviewer, s8_repos, engine, monkeypatch, tmp_path
):
    monkeypatch.setattr(run_discussion, "apply_async", lambda *a, **kw: None)
    runner = bootstrap.build_discussion_runner(Settings(discussion_dir=tmp_path), engine=engine)
    proposal = checked(manual(reviewer, s8_repos))
    skill = {"skill_id": proposal["skill_id"]}
    path = API + "/discussions/proposal/" + proposal["proposal_id"]

    def send(kind, text, key):
        page = checked(reviewer.get(path, params=skill))
        turn = checked(
            reviewer.post(
                path + "/turns",
                params=skill,
                json=dict(
                    kind=kind, text=text, client_id=key, expected_version=page["evidence_version"]
                ),
            )
        )
        runner.run(checked(reviewer.get(path, params=skill))["discussion_id"])
        return API + "/drafts/" + turn["turn_id"]

    old = send("draft", "先比较现有改法", "d1")
    earlier = checked(reviewer.get(old, params=skill))
    assert earlier["current_diff"] == proposal["git_diff_text"] and earlier["can_apply"]
    assert "-核对工具链版本。" in earlier["replacement_diff"]
    assert (
        reviewer.post(
            old + "/apply", params=skill, headers={"x-bwd-user": "alpha"}, json=earlier["expected"]
        ).status_code
        == 403
    )
    send("constraint", "仅旧模块保留 Java 11", "c1")
    stale = reviewer.post(old + "/apply", params=skill, json=earlier["expected"])
    assert stale.status_code == 409 and "约束" in stale.text
    new = send("draft", "按新的条件起草", "d2")
    preview = checked(reviewer.get(new, params=skill))
    assert preview["turn"]["constraints"] == ["仅旧模块保留 Java 11"]
    revision = checked(reviewer.post(new + "/apply", params=skill, json=preview["expected"]))
    assert revision["revision"] == 2 and revision["s8a_receipt_id"] != proposal["s8a_receipt_id"]
    assert (
        checked(reviewer.post(new + "/apply", params=skill, json=preview["expected"])) == revision
    )
    hist = checked(
        reviewer.get(API + "/proposals/" + proposal["proposal_id"] + "/revisions", params=skill)
    )
    assert [v["revision"] for v in hist] == [2, 1]
    assert (
        hist[0]["turn_id"] == preview["turn"]["turn_id"]
        and hist[1]["diff"] == proposal["git_diff_text"]
    )
    assert review(reviewer, proposal).status_code == 409
    current = checked(reviewer.get(API + "/proposals", params=skill))[0]
    assert current["status"] == "pending_review" and "Java 11" in current["git_diff_text"]
    approved = checked(review(reviewer, current))
    assert checked(review(reviewer, current)) == approved
    receipt = checked(verify(reviewer, approved))
    assert receipt["proposal_revisions"][0]["revision"] == 2


def test_pattern_first_proposal_and_baseline_race(
    reviewer, s8_repos, engine, board, monkeypatch, tmp_path
):
    from concurrent.futures import ThreadPoolExecutor

    from s8_fixtures import GENERIC, NOTE
    from sqlalchemy.orm import Session
    from workbench_fixtures import WEEK, card, pattern, task

    from bwd.adapters.git import git

    monkeypatch.setattr(run_discussion, "apply_async", lambda *a, **kw: None)
    runner = bootstrap.build_discussion_runner(Settings(discussion_dir=tmp_path), engine=engine)
    skill = {"skill_id": "ci-self-healing", "week_key": WEEK}
    with Session(engine) as db, db.begin():
        pattern(db, "draft-only")
        task(db, "draft-evidence")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        card(db, "draft-evidence").pattern_id = "draft-only"
    path = API + "/discussions/pattern/draft-only"

    def draft(key):
        v = checked(reviewer.get(path, params=skill))
        t = checked(
            reviewer.post(
                path + "/turns",
                params=skill,
                json={
                    "kind": "draft",
                    "client_id": key,
                    "text": "仅调整当前规则",
                    "expected_version": v["evidence_version"],
                },
            )
        )
        runner.run(checked(reviewer.get(path, params=skill))["discussion_id"])
        return API + "/drafts/" + t["turn_id"]

    old = draft("old")
    first = checked(reviewer.get(old, params=skill))
    assert first["expected"]["proposal_id"] is None
    tree = s8_repos.root / GENERIC
    (tree / NOTE).write_text("New verified baseline\n")
    git(tree, "commit", "-qam", "verified baseline")
    git(tree, "push", str(s8_repos.root / (GENERIC + ".git")), "HEAD:refs/bwd/seed")
    stale = reviewer.post(old + "/apply", params=skill, json=first["expected"])
    assert stale.status_code == 409 and "基线" in stale.text
    new = draft("new")
    d = checked(reviewer.get(new, params=skill))
    with ThreadPoolExecutor(2) as pool:
        copies = list(
            pool.map(
                lambda _: checked(reviewer.post(new + "/apply", params=skill, json=d["expected"])),
                range(2),
            )
        )
    assert copies[0] == copies[1] and copies[0]["revision"] == 1
    assert copies[0]["base"] != first["expected"]["base_version"]
    assert len(checked(reviewer.get(API + "/proposals", params=skill))) == 1


def test_approval_rechecks_conditions_after_transfer(
    reviewer, s8_repos, engine, monkeypatch, tmp_path
):
    monkeypatch.setattr(run_discussion, "apply_async", lambda *a, **kw: None)
    p = checked(manual(reviewer, s8_repos))
    scope = {"skill_id": p["skill_id"]}
    path = API + "/discussions/proposal/" + p["proposal_id"]

    def send(kind, message):
        page = checked(reviewer.get(path, params=scope))
        return checked(
            reviewer.post(
                path + "/turns",
                params=scope,
                json={
                    "client_id": kind,
                    "kind": kind,
                    "text": message,
                    "expected_version": page["evidence_version"],
                },
            )
        )

    t = send("draft", "只核对本模块")
    runner = bootstrap.build_discussion_runner(Settings(discussion_dir=tmp_path), engine=engine)
    runner.run(checked(reviewer.get(path, params=scope))["discussion_id"])
    draft = API + "/drafts/" + t["turn_id"]
    body = checked(reviewer.get(draft, params=scope))["expected"]
    checked(reviewer.post(draft + "/apply", params=scope, json=body))
    current = checked(reviewer.get(API + "/proposals", params=scope))[0]
    send("constraint", "新增长期支持的兼容条件")
    stale = review(reviewer, current)
    assert stale.status_code == 409 and "约束" in stale.text
    assert checked(reviewer.get(API + "/proposals", params=scope))[0]["status"] == "pending_review"
