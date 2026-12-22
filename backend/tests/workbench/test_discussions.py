from rework11_fixtures import reviewer, s8_repos
from s8_fixtures import checked, manual
from workbench_fixtures import API

__all__ = ["reviewer", "s8_repos"]


def test_spec_review_can_quote_verified_patch_before_human_approval(reviewer, s8_repos, engine):
    from s8_fixtures import GENERIC, SKILL, review
    from sqlalchemy.orm import Session

    from bwd.kernel.models import ImprovementProposal

    p = checked(
        manual(reviewer, s8_repos, SKILL, repo=GENERIC, change=lambda s: s.replace("确认", "核对"))
    )
    assert p["status"] == "NEEDS_SPEC_REVIEW" and p["blocking_error"]
    url = API + "/discussions/proposal/" + p["proposal_id"]
    query = {"skill_id": p["skill_id"]}
    refs = checked(reviewer.get(url, params=query))["references"]
    assert any(
        r["proposal_id"] == p["proposal_id"] and p["git_diff_text"] in r["text"] for r in refs
    )
    assert review(reviewer, p).status_code == 409
    with Session(engine) as db, db.begin():
        db.get_one(ImprovementProposal, p["proposal_id"]).git_diff_text += "\n"
    assert not any(r["proposal_id"] for r in checked(reviewer.get(url, params=query))["references"])


def test_existing_plan_keeps_its_own_files_and_diff_in_the_shared_pattern_conversation(
    reviewer, s8_repos, engine, board, monkeypatch, tmp_path
):
    from sqlalchemy.orm import Session
    from workbench_fixtures import WEEK, card, pattern, task

    from bwd.apps import bootstrap
    from bwd.apps.worker.main import run_discussion
    from bwd.kernel.settings import Settings

    monkeypatch.setattr(run_discussion, "apply_async", lambda *args, **kwargs: None)
    with Session(engine) as db, db.begin():
        pattern(db, "disc-existing-plan")
        task(db, "plan-example")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        card(db, "plan-example").pattern_id = "disc-existing-plan"
    p = checked(manual(reviewer, s8_repos, pattern_id="disc-existing-plan"))
    path = API + "/discussions/proposal/" + p["proposal_id"]
    root = API + "/discussions/pattern/disc-existing-plan"
    query = {"skill_id": p["skill_id"], "week_key": WEEK}
    view = checked(reviewer.get(path, params=query))
    assert view["subject_kind"] == "pattern"
    assert (view["repo"], view["paths"]) == (p["target_repo"], p["target_files"])
    ref = next(r for r in view["references"] if r["proposal_id"] == p["proposal_id"])
    assert ref["version"] == p["diff_sha256"] and p["git_diff_text"] in ref["text"]
    checked(
        reviewer.post(
            path + "/turns",
            params=query,
            json={
                "client_id": "review-current-plan",
                "kind": "draft",
                "text": "核对现有改法",
                "references": [ref["ref"]],
                "expected_version": view["evidence_version"],
            },
        )
    )
    thread = checked(reviewer.get(root, params=query))["discussion_id"]
    bootstrap.build_discussion_runner(Settings(discussion_dir=tmp_path), engine=engine).run(thread)
    t = checked(reviewer.get(root, params=query))["turns"][0]
    assert t["state"] == "completed" and p["target_files"][0] in t["diff"]
    assert t["references"][0]["version"] == p["diff_sha256"]
    result = checked(
        reviewer.post(
            path + "/decisions",
            params=query,
            json={
                "client_id": "wait",
                "kind": "awaiting_evidence",
                "owner": "构建组",
                "text": "需要旧模块的回执",
                "expected_version": view["evidence_version"],
            },
        )
    )
    assert result["decision"]["current"]
    assert checked(reviewer.get(root, params=query))["decision"]["current"]


def test_discussion_rounds_survive_reload_and_preserve_the_proposal(reviewer, s8_repos):
    proposal = checked(manual(reviewer, s8_repos))
    url = API + "/discussions/proposal/" + proposal["proposal_id"]
    scope = {"skill_id": proposal["skill_id"], "week_key": proposal["week_key"]}
    opened = checked(reviewer.get(url, params=scope))
    assert opened["turns"] == [] and opened["decision"] is None
    message = dict(
        client_id="test-action-one",
        kind="constraint",
        text="旧模块必须兼容 Java 11",
        expected_version=opened["evidence_version"],
    )
    first = checked(reviewer.post(url + "/turns", params=scope, json=message))
    again = checked(reviewer.post(url + "/turns", params=scope, json=message))
    assert first["turn_id"] == again["turn_id"]
    assert (
        reviewer.post(
            url + "/turns", params=scope, json=message | {"text": "different"}
        ).status_code
        == 409
    )
    history = checked(reviewer.get(url, params=scope))
    assert [t["text"] for t in history["turns"]] == ["旧模块必须兼容 Java 11"]
    note = dict(
        client_id="test-decision",
        kind="awaiting_evidence",
        text="补充外验日志",
        owner="构建组",
        expected_version=history["evidence_version"],
    )
    decision = checked(reviewer.post(url + "/decisions", params=scope, json=note))
    assert decision["decision"]["kind"] == "awaiting_evidence"
    assert checked(reviewer.get(API + "/proposals"))[0]["status"] == proposal["status"]


def test_worker_resumes_ordered_conversation_validates_the_diff_and_recovers_uncertain_delivery(
    reviewer, s8_repos, demo_targets, monkeypatch, tmp_path
):
    from sqlalchemy.orm import Session

    from bwd.apps import bootstrap
    from bwd.apps.worker.main import run_discussion
    from bwd.kernel.models import WorkbenchDiscussionTurn
    from bwd.kernel.settings import Settings

    monkeypatch.setattr(run_discussion, "apply_async", lambda *args, **kwargs: None)
    engine, _, _ = demo_targets
    cfg = Settings(discussion_dir=tmp_path / "sessions")
    p = checked(manual(reviewer, s8_repos))
    url = API + "/discussions/proposal/" + p["proposal_id"]
    scope = {"skill_id": p["skill_id"]}

    def page():
        return checked(reviewer.get(url, params=scope))

    def send(i, kind, msg):
        return checked(
            reviewer.post(
                url + "/turns",
                params=scope,
                json=dict(
                    client_id="action-" + str(i),
                    kind=kind,
                    text=msg,
                    expected_version=page()["evidence_version"],
                ),
            )
        )

    one = send(1, "question", "核对现场")
    two = send(2, "constraint", "旧模块必须兼容 Java 11")
    thread = page()["discussion_id"]

    def worker():
        bootstrap.build_discussion_runner(cfg, engine=engine).run(thread)

    worker()
    third = send(3, "draft", "比较方案并写出改动")
    worker()
    turns = page()["turns"]
    assert [t["turn_id"] for t in turns] == [one["turn_id"], two["turn_id"], third["turn_id"]]
    assert [t["state"] for t in turns] == ["completed"] * 3
    assert turns[2]["continuity"] == "resumed" and "Java 11" in turns[2]["diff"]
    assert turns[2]["constraints"] == ["旧模块必须兼容 Java 11"]
    # Dropping the DB callback simulates death after the adapter durably saved its receipt.
    with Session(engine) as db, db.begin():
        row = db.get_one(WorkbenchDiscussionTurn, third["turn_id"])
        row.state, row.result = "running", None
    worker()
    assert page()["turns"][2]["diff"] == turns[2]["diff"]
    # A missing journal must never cause unattended re-execution of an unknown delivery.
    import shutil

    shutil.rmtree(cfg.discussion_dir)
    with Session(engine) as db, db.begin():
        row = db.get_one(WorkbenchDiscussionTurn, third["turn_id"])
        row.state, row.result = "running", None
    worker()
    assert page()["turns"][2]["state"] == "interrupted"
    checked(reviewer.post(url + "/turns/" + third["turn_id"] + "/retry", params=scope))
    worker()
    assert page()["turns"][2]["continuity"] == "rebuilt"
    assert len(page()["turns"]) == 3


def test_narrower_grants_hide_source_and_derived_reply_and_rotate_external_session(
    reviewer, s8_repos, board, demo_targets, monkeypatch, tmp_path
):
    from sqlalchemy.orm import Session
    from workbench_fixtures import WEEK, card, task

    from bwd.adapters.mock.auth import MockHeaderAuth
    from bwd.apps import bootstrap
    from bwd.apps.worker.main import run_discussion
    from bwd.kernel.models import WorkbenchDiscussionTurn
    from bwd.kernel.settings import Settings

    monkeypatch.setattr(run_discussion, "apply_async", lambda *args, **kwargs: None)
    engine, _, _ = demo_targets
    with Session(engine) as db, db.begin():
        task(db, "disc-alpha")
        task(db, "disc-beta", product="beta", project="web")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        ids = []
        for key in ("disc-alpha", "disc-beta"):
            c = card(db, key)
            c.evidence_refs = [{"kind": "round", "round_no": 1}]
            ids.append(c.card_id)
    p = checked(manual(reviewer, s8_repos, evidence_card_ids=ids))
    url = API + "/discussions/proposal/" + p["proposal_id"]
    scope = {"skill_id": p["skill_id"]}
    full = checked(reviewer.get(url, params=scope))
    old = checked(
        reviewer.post(
            url + "/turns",
            params=scope,
            json={
                "client_id": "wide",
                "text": "一次性私有依据",
                "kind": "question",
                "expected_version": full["evidence_version"],
                "references": [r["ref"] for r in full["references"]],
            },
        )
    )
    cfg = Settings(discussion_dir=tmp_path / "sessions")
    runner = bootstrap.build_discussion_runner(cfg, engine=engine)
    thread = checked(reviewer.get(url, params=scope))["discussion_id"]
    runner.run(thread)
    assert checked(reviewer.get(url, params=scope))["turns"][0]["state"] == "completed"
    wide = MockHeaderAuth().resolve_caller({"x-bwd-user": "reviewer"})
    restricted = wide.model_copy(
        update={"allowed_products": frozenset({"alpha"}), "allowed_projects": frozenset({"core"})}
    )
    monkeypatch.setattr(MockHeaderAuth, "resolve_caller", lambda self, headers: restricted)
    narrow = checked(reviewer.get(url, params=scope))
    assert narrow["turns"] == [] and narrow["discussion_id"] is None
    assert "disc-beta" not in str(narrow)
    new = checked(
        reviewer.post(
            url + "/turns",
            params=scope,
            json={
                "client_id": "narrow",
                "text": "只核对当前资料",
                "kind": "question",
                "expected_version": narrow["evidence_version"],
                "references": [narrow["references"][0]["ref"]],
            },
        )
    )
    runner.run(thread)
    result = checked(reviewer.get(url, params=scope))
    assert len(result["turns"]) == 1 and result["turns"][0]["state"] == "completed"
    with Session(engine) as db:
        a = db.get_one(WorkbenchDiscussionTurn, old["turn_id"])
        b = db.get_one(WorkbenchDiscussionTurn, new["turn_id"])
        assert (
            a.result["workspace"] != b.result["workspace"] and a.turn_id not in b.result["lineage"]
        )
    assert (
        reviewer.post(url + "/turns/" + old["turn_id"] + "/retry", params=scope).status_code == 404
    )


def test_decision_applies_to_exact_pattern_evidence_and_preserves_original_after_merge(
    reviewer, board, engine, s8_repos, monkeypatch
):
    from sqlalchemy.orm import Session
    from workbench_fixtures import WEEK, card, pattern, task

    from bwd.apps import bootstrap
    from bwd.kernel.settings import Settings

    with Session(engine) as db, db.begin():
        task(db, "disc-pattern")
        pattern(db, "disc-old")
        pattern(db, "disc-survivor")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        card(db, "disc-pattern").pattern_id = "disc-old"
    url = API + "/discussions/pattern/disc-old"
    scope = {"skill_id": "ci-self-healing", "week_key": WEEK}
    data = checked(reviewer.get(url, params=scope))
    body = {
        "client_id": "decide-once",
        "kind": "no_change",
        "text": "相同证据暂不修改",
        "expected_version": data["evidence_version"],
    }
    assert checked(reviewer.post(url + "/decisions", params=scope, json=body))["decision"][
        "current"
    ]
    svc = bootstrap.build_discussions(Settings(), engine=engine)
    with Session(engine) as db:
        assert svc.suppressed(
            db, bootstrap.build_auth(Settings()), scope["skill_id"], "disc-old", WEEK
        )
    evidence = API + "/patterns/disc-old/evidence"
    item = checked(reviewer.get(evidence, params=scope))["items"][0]
    checked(
        reviewer.post(
            evidence + "/" + item["card_id"],
            json={
                "skill_id": scope["skill_id"],
                "expected_revision": item["revision"],
                "expected_source": item["source_version"],
                "verdict": "refutes",
                "round_no": 1,
                "note": "核实为反例，不能直接改所有模块",
            },
        )
    )
    updated = checked(reviewer.get(url, params=scope))
    assert not updated["decision"]["current"]
    proof = next(r for r in updated["references"] if r["ref"].startswith("judgement:"))
    assert "反驳" in proof["text"] and "不能直接改所有模块" in proof["text"]
    with Session(engine) as db:
        assert not svc.suppressed(
            db, bootstrap.build_auth(Settings()), scope["skill_id"], "disc-old", WEEK
        )
    with Session(engine) as db, db.begin():
        card(db, "disc-pattern").root_cause = "新证据出现"
    assert not checked(reviewer.get(url, params=scope))["decision"]["current"]
    with Session(engine) as db, db.begin():
        from bwd.kernel.models import ProblemPattern

        db.get_one(ProblemPattern, "disc-old").merged_into_pattern_id = "disc-survivor"
    merged = checked(reviewer.get(API + "/discussions/pattern/disc-survivor", params=scope))
    assert "disc-old" in merged["related_patterns"]
    old = checked(reviewer.get(url, params=scope))
    assert old["turns"][0]["text"] == "相同证据暂不修改"
    reopened = checked(
        reviewer.post(
            url + "/decisions",
            params=scope,
            json=body
            | {
                "client_id": "reopen",
                "kind": "reopen",
                "expected_version": old["evidence_version"],
            },
        )
    )
    assert reopened["decision"]["kind"] == "reopen"


def test_human_constraint_survives_interrupted_agent_reply(
    reviewer, s8_repos, engine, monkeypatch, tmp_path
):
    from bwd.apps import bootstrap
    from bwd.apps.worker.main import run_discussion
    from bwd.kernel.settings import Settings

    monkeypatch.setattr(run_discussion, "apply_async", lambda *args, **kwargs: None)
    p = checked(manual(reviewer, s8_repos))
    url = API + "/discussions/proposal/" + p["proposal_id"]
    scope = {"skill_id": p["skill_id"]}
    v = checked(reviewer.get(url, params=scope))["evidence_version"]

    def ask(kind, text):
        checked(
            reviewer.post(
                url + "/turns",
                params=scope,
                json={
                    "kind": kind,
                    "text": text,
                    "client_id": kind,
                    "expected_version": v,
                },
            )
        )

    ask("constraint", "旧模块必须保留 Java 11")
    thread = checked(reviewer.get(url, params=scope))["discussion_id"]
    runner = bootstrap.build_discussion_runner(Settings(discussion_dir=tmp_path), engine=engine)
    with monkeypatch.context() as m:

        def offline(*args):
            raise OSError("peer offline")

        m.setattr(runner.peer, "exchange", offline)
        runner.run(thread)
    ask("draft", "请按上轮条件给出改动")
    runner.run(thread)
    failed, draft = checked(reviewer.get(url, params=scope))["turns"]
    assert failed["state"] == "interrupted" and not failed["answer"]
    assert draft["state"] == "completed" and draft["constraints"] == [failed["text"]]
    assert "Java 11" in draft["diff"]


def test_human_only_knowledge_is_never_sent_and_a_revocation_hides_derived_turns(
    reviewer, board, s8_repos, engine, monkeypatch, tmp_path
):
    from sqlalchemy import update
    from sqlalchemy.orm import Session
    from workbench_fixtures import WEEK, card, pattern, task

    from bwd.apps import bootstrap
    from bwd.apps.worker.main import run_discussion
    from bwd.kernel.models import KbSnapshot, ProblemPattern
    from bwd.kernel.settings import Settings

    monkeypatch.setattr(run_discussion, "apply_async", lambda *args, **kwargs: None)
    cfg = Settings(discussion_dir=tmp_path / "journals")
    kb = bootstrap.build_kb(cfg, engine=engine)

    def publish(snap):
        with Session(engine) as db, db.begin():
            db.execute(update(KbSnapshot).values(is_active_release=False))
            db.get_one(KbSnapshot, snap.snapshot_id).is_active_release = True

    pin = kb.build(s8_repos.heads)
    publish(pin)
    with Session(engine) as db, db.begin():
        task(db, "source-alpha")
        pattern(db, "source-original")
        pattern(db, "source-survivor")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        card(db, "source-alpha").pattern_id = "source-original"
    path = API + "/discussions/pattern/source-original"
    query = {"skill_id": "ci-self-healing", "week_key": WEEK}
    view = checked(reviewer.get(path, params=query))

    def ask(key, doc):
        return reviewer.post(
            path + "/turns",
            params=query,
            json={
                "kind": "question",
                "client_id": key,
                "expected_version": view["evidence_version"],
                "text": "请核对案例",
                "knowledge": [
                    {
                        "snapshot_id": pin.snapshot_id,
                        "node_ref": "bwd-kb-alpha:" + doc,
                        "product": "alpha",
                        "project": "core",
                    }
                ],
            },
        )

    assert ask("deny", "CASE-0003").status_code == 404
    assert checked(reviewer.get(path, params=query))["turns"] == []
    checked(ask("allow", "CASE-0001"))
    thread = checked(reviewer.get(path, params=query))["discussion_id"]
    bootstrap.build_discussion_runner(cfg, engine=engine).run(thread)
    prior = checked(reviewer.get(path, params=query))
    assert prior["turns"][0]["state"] == "completed" and prior["turns"][0]["references"][0][
        "node_ref"
    ].endswith("CASE-0001")
    s8_repos.change("bwd-kb-alpha", "CASE-0001", title="普通的标题更新")
    s8_repos.commit("bwd-kb-alpha")
    publish(kb.build(s8_repos.heads))
    assert (
        checked(reviewer.get(path, params=query))["turns"][0]["references"]
        == prior["turns"][0]["references"]
    )
    s8_repos.change("bwd-kb-alpha", "PIT-0001", ai_access=False)
    s8_repos.commit("bwd-kb-alpha")
    publish(kb.build(s8_repos.heads))
    assert checked(reviewer.get(path, params=query))["discussion_id"] is None
    assert ask("private-linked-warning", "CASE-0001").status_code == 404
    s8_repos.change("bwd-kb-alpha", "PIT-0001", ai_access=True)
    s8_repos.change("bwd-kb-alpha", "CASE-0001", ai_access=False)
    s8_repos.commit("bwd-kb-alpha")
    replacement = kb.build(s8_repos.heads)
    assert replacement.snapshot_id != pin.snapshot_id
    publish(replacement)
    current = checked(reviewer.get(path, params=query))
    assert current["turns"] == [] and current["discussion_id"] is None
    assert ask("rejected-after-revocation", "CASE-0001").status_code == 404
    with Session(engine) as db, db.begin():
        db.get_one(ProblemPattern, "source-original").merged_into_pattern_id = "source-survivor"
    alias = checked(reviewer.get(path, params=query))
    root = checked(reviewer.get(API + "/discussions/pattern/source-survivor", params=query))
    assert alias == root and alias["subject_id"] == "source-survivor"


def test_rebinding_skill_removes_original_target_and_its_derived_answers(
    reviewer, s8_repos, engine, monkeypatch, tmp_path
):
    from sqlalchemy.orm import Session
    from workbench_fixtures import WEEK, pattern

    from bwd.apps import bootstrap
    from bwd.apps.worker.main import run_discussion
    from bwd.kernel.models import Skill
    from bwd.kernel.settings import Settings

    with Session(engine) as db, db.begin():
        pattern(db, "rebind-target")
    monkeypatch.setattr(run_discussion, "apply_async", lambda *args, **kwargs: None)
    runner = bootstrap.build_discussion_runner(Settings(discussion_dir=tmp_path), engine=engine)
    url = API + "/discussions/pattern/rebind-target"
    q = {"skill_id": "ci-self-healing", "week_key": WEEK}
    for n in range(2):
        view = checked(reviewer.get(url, params=q))
        checked(
            reviewer.post(
                url + "/turns",
                params=q,
                json={
                    "kind": "question",
                    "client_id": str(n),
                    "text": "复核目标文件",
                    "expected_version": view["evidence_version"],
                },
            )
        )
        runner.run(checked(reviewer.get(url, params=q))["discussion_id"])
    assert len(checked(reviewer.get(url, params=q))["turns"]) == 2
    with Session(engine) as db, db.begin():
        db.get_one(Skill, q["skill_id"]).skill_dir = "skills/rebound"
    assert checked(reviewer.get(url, params=q))["turns"] == []
