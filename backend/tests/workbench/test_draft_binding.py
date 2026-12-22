import hashlib
import json

from rework11_fixtures import reviewer, s8_repos
from s8_fixtures import GENERIC, NOTE, SKILL, checked, manual, review, verify
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from workbench_fixtures import API, WEEK, card, pattern, task

from bwd.adapters.git import git
from bwd.apps import bootstrap
from bwd.apps.worker.main import run_discussion
from bwd.domains.workbench._internal import draft_comparison
from bwd.domains.workbench._internal.s7_submission import S7Submission
from bwd.kernel.models import ImprovementProposal, ProblemPattern, S8CheckReceipt, Skill
from bwd.kernel.settings import Settings

__all__ = ["reviewer", "s8_repos"]


def ask(http, runner, kind, key, scope, text):
    chat = API + "/discussions/" + kind + "/" + key
    current = checked(http.get(chat, params=scope))
    sent = checked(
        http.post(
            chat + "/turns",
            params=scope,
            json={
                "kind": "draft",
                "text": text,
                "client_id": "draft-" + str(len(current["turns"])),
                "expected_version": current["evidence_version"],
            },
        )
    )
    runner.run(checked(http.get(chat, params=scope))["discussion_id"])
    return API + "/drafts/" + sent["turn_id"]


def test_ref_move_during_s8a_rolls_back_receipt_and_revision(
    reviewer, s8_repos, engine, monkeypatch, tmp_path
):
    monkeypatch.setattr(run_discussion, "apply_async", lambda *a, **kw: None)
    runner = bootstrap.build_discussion_runner(Settings(discussion_dir=tmp_path), engine=engine)
    p = checked(manual(reviewer, s8_repos, NOTE, repo=GENERIC))
    scope = {"skill_id": p["skill_id"]}
    draft = ask(reviewer, runner, "proposal", p["proposal_id"], scope, "最小改动")
    expected = checked(reviewer.get(draft, params=scope))["expected"]
    with Session(engine) as db:
        count = db.scalar(select(func.count()).select_from(S8CheckReceipt))
    original = S7Submission.check

    def move_after_check(self, db, row):
        original(self, db, row)
        tree = s8_repos.root / GENERIC
        (tree / NOTE).write_text("Updated verified file\n")
        git(tree, "commit", "-qam", "Advance source during S8a")
        git(tree, "push", str(s8_repos.root / (GENERIC + ".git")), "HEAD:refs/bwd/seed")

    monkeypatch.setattr(S7Submission, "check", move_after_check)
    denied = reviewer.post(draft + "/apply", params=scope, json=expected)
    assert denied.status_code == 409 and "预检期间" in denied.text
    history = checked(
        reviewer.get(API + "/proposals/" + p["proposal_id"] + "/revisions", params=scope)
    )
    assert len(history) == 1 and history[0]["s8a_receipt_id"] == p["s8a_receipt_id"]
    with Session(engine) as db:
        assert count == db.scalar(select(func.count()).select_from(S8CheckReceipt))


def test_merged_alias_creates_survivor_then_binds_active_proposal_across_weeks(
    reviewer, s8_repos, engine, board, monkeypatch, tmp_path
):
    monkeypatch.setattr(run_discussion, "apply_async", lambda *a, **kw: None)
    runner = bootstrap.build_discussion_runner(Settings(discussion_dir=tmp_path), engine=engine)
    scope = {"skill_id": "ci-self-healing", "week_key": WEEK}
    tree = s8_repos.root / GENERIC
    guide = tree / SKILL
    # A normal-sized entry keeps this scenario within the real 3% S8a size limit.
    guide.write_text(
        guide.read_text()
        + "\n"
        + "\n".join(f"{n}. 核对该模块的构建入口、依赖和工具链记录。" for n in range(35))
        + "\n"
    )
    catalog = tree / "evals/ci-self-healing/behaviors.json"
    clauses = json.loads(catalog.read_text())
    for clause in clauses:
        if clause["source"] == SKILL:
            clause["sha256"] = hashlib.sha256(guide.read_bytes()).hexdigest()
    catalog.write_text(json.dumps(clauses, ensure_ascii=False, indent=2) + "\n")
    git(tree, "commit", "-qam", "Document the test module checklist")
    git(tree, "push", str(s8_repos.root / (GENERIC + ".git")), "HEAD:refs/bwd/seed", "HEAD:main")
    with Session(engine) as db, db.begin():
        for key in ("before-merge", "survivor"):
            pattern(db, key)
        task(db, "draft-alias")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        card(db, "draft-alias").pattern_id = "before-merge"
    ask(reviewer, runner, "pattern", "before-merge", scope, "合并前的讨论")
    with Session(engine) as db, db.begin():
        db.get_one(ProblemPattern, "before-merge").merged_into_pattern_id = "survivor"
    draft = ask(reviewer, runner, "pattern", "before-merge", scope, "合并后按原记录核查")
    initial = checked(reviewer.get(draft, params=scope))
    rev = checked(reviewer.post(draft + "/apply", params=scope, json=initial["expected"]))
    with Session(engine) as db:
        assert db.get_one(ImprovementProposal, rev["proposal_id"]).pattern_id == "survivor"
    with Session(engine) as db:
        assert rev["initial_status"] == "NEEDS_SPEC_REVIEW", db.get_one(
            S8CheckReceipt, rev["s8a_receipt_id"]
        ).blocking_error
    formal = API + "/discussions/proposal/" + rev["proposal_id"]
    current = checked(reviewer.get(formal, params=scope))
    checked(
        reviewer.post(
            formal + "/turns",
            params=scope,
            json={
                "kind": "constraint",
                "text": "合并后保留 Java 11",
                "client_id": "survivor-constraint",
                "expected_version": current["evidence_version"],
            },
        )
    )
    denied = review(
        reviewer,
        checked(reviewer.get(API + "/proposals", params=scope))[0],
        confirmed_clause_ids=["ENTRY-001"],
    )
    assert denied.status_code == 409 and "合并后保留 Java 11" in denied.text
    # A fresh draft in the original alias must receive the real constraint from the survivor.
    alias_draft = ask(reviewer, runner, "pattern", "before-merge", scope, "在旧入口核对最新条件")
    alias_view = checked(reviewer.get(alias_draft, params=scope))
    assert "合并后保留 Java 11" in alias_view["turn"]["constraints"] and alias_view["can_apply"]
    alias_revision = checked(
        reviewer.post(alias_draft + "/apply", params=scope, json=alias_view["expected"])
    )
    assert (
        alias_revision["revision"] == 2 and alias_revision["initial_status"] == "NEEDS_SPEC_REVIEW"
    )
    approved = checked(
        review(
            reviewer,
            checked(reviewer.get(API + "/proposals", params=scope))[0],
            confirmed_clause_ids=["ENTRY-001"],
        )
    )
    current = checked(reviewer.get(formal, params=scope))
    checked(
        reviewer.post(
            formal + "/turns",
            params=scope,
            json={
                "kind": "constraint",
                "text": "再核对目标模块",
                "client_id": "pre-bundle",
                "expected_version": current["evidence_version"],
            },
        )
    )
    bundle = verify(reviewer, approved)
    assert bundle.status_code == 409 and "再核对目标模块" in bundle.text
    later = scope | {"week_key": "2026-W49"}
    second = ask(reviewer, runner, "pattern", "survivor", later, "下周追问同一个已有方案")
    next_view = checked(reviewer.get(second, params=later))
    assert next_view["expected"]["proposal_id"] == rev["proposal_id"]
    revised = checked(reviewer.post(second + "/apply", params=later, json=next_view["expected"]))
    assert revised["revision"] == 3 and revised["proposal_id"] == rev["proposal_id"]
    assert (
        checked(
            review(
                reviewer,
                checked(reviewer.get(API + "/proposals", params=scope))[0],
                confirmed_clause_ids=["ENTRY-001"],
            )
        )["status"]
        == "approved"
    )
    # After the first proposal closes, a second formal proposal in this family has its own choices.
    with Session(engine) as db, db.begin():
        db.get_one(ImprovementProposal, rev["proposal_id"]).status = "rejected"
    new = checked(
        manual(reviewer, s8_repos, SKILL, repo=GENERIC, pattern_id="survivor", week_key="2026-W49")
    )
    choices = checked(
        reviewer.get(API + "/proposals/" + new["proposal_id"] + "/drafts", params=later)
    )
    assert choices == []
    old_choices = checked(
        reviewer.get(API + "/proposals/" + rev["proposal_id"] + "/drafts", params=later)
    )
    assert {t["turn_id"] for t in old_choices} == {
        rev["turn_id"],
        revised["turn_id"],
        alias_draft.rsplit("/", 1)[1],
    }


def test_s8b_pins_a_verified_legacy_approval_for_every_input(reviewer, s8_repos, engine):
    a = checked(review(reviewer, checked(manual(reviewer, s8_repos))))
    b = checked(review(reviewer, checked(manual(reviewer, s8_repos, NOTE, repo=GENERIC))))
    with Session(engine) as db, db.begin():
        row = db.get_one(ImprovementProposal, a["proposal_id"])
        row.recommended_eval_tags = {
            k: v
            for k, v in row.recommended_eval_tags.items()
            if k not in ("approval_record", "revision")
        }
    candidate = checked(verify(reviewer, a, b))
    pins = {r["proposal_id"]: r for r in candidate["proposal_revisions"]}
    assert set(pins) == {a["proposal_id"], b["proposal_id"]}
    legacy = pins[a["proposal_id"]]
    assert (
        legacy["s8a_receipt_id"] == a["s8a_receipt_id"]
        and legacy["diff_sha256"] == a["diff_sha256"]
    )
    assert (
        legacy["base_version"] == a["base_version"]
        and legacy["revision"] is None
        and legacy["approved_by"] is None
    )
    assert pins[b["proposal_id"]]["approval_id"]


def test_diff_comparison_never_reads_a_path_outside_current_skill(
    reviewer, s8_repos, board, engine, tmp_path, monkeypatch
):
    monkeypatch.setattr(run_discussion, "apply_async", lambda *a, **kw: None)
    runner = bootstrap.build_discussion_runner(Settings(discussion_dir=tmp_path), engine=engine)
    p = checked(manual(reviewer, s8_repos, SKILL, repo=GENERIC))
    with Session(engine) as db, db.begin():
        pattern(db, "rebound-draft")
        task(db, "rebound-source")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        card(db, "rebound-source").pattern_id = "rebound-draft"
        db.get_one(Skill, "ci-self-healing").skill_dir = "skills/ci-self-healing/references"
    tree = s8_repos.root / GENERIC
    (tree / "skills/ci-self-healing/references/SKILL.md").write_text("# New bound Skill\n")
    git(tree, "add", ".")
    git(tree, "commit", "-qm", "New registered Skill directory")
    git(tree, "push", str(s8_repos.root / (GENERIC + ".git")), "HEAD:refs/bwd/seed")
    scope = {"skill_id": "ci-self-healing", "week_key": WEEK}
    draft = ask(reviewer, runner, "pattern", "rebound-draft", scope, "核对当前登记目录")
    with Session(engine) as db, db.begin():
        db.get_one(ImprovementProposal, p["proposal_id"]).pattern_id = "rebound-draft"

    def forbidden(*a, **kw):
        raise AssertionError("raw comparison attempted on a file outside the current binding")

    monkeypatch.setattr(draft_comparison, "compare", forbidden)
    data = checked(reviewer.get(draft, params=scope))
    assert data["current_proposal_id"] == p["proposal_id"] and data["turn"]["diff"]
    assert data["replacement_diff"] is None and not data["can_apply"]
