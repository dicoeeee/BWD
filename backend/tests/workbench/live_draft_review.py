"""Opt-in iCode/DeepSeek → selected draft → real S8a in a disposable verified sample repository."""

import json
import os
import subprocess
import sys
import time
from uuid import uuid4

from fastapi.testclient import TestClient
from s8_fixtures import GENERIC, NOTE, checked, manual, s8_repos
from sqlalchemy.orm import Session
from workbench_fixtures import API, WEEK, card, task

from bwd.adapters.git import git
from bwd.apps.api.main import create_app
from bwd.kernel.models import S8CheckReceipt
from bwd.kernel.settings import ROOT

__all__ = ["s8_repos"]
CONDITION = "只有标记 legacy-compat 的旧模块需要保留 Java 11，其他模块段落原样保留。"
OTHER = "## Other modules\nUse the standard build image.\n"


def test_synthetic_deepseek_draft_to_s8a(s8_repos, demo_targets, board, monkeypatch, tmp_path):
    assert os.environ.get("BWD_DISCUSSION_MODE") == "icode" and os.environ.get(
        "BWD_DISCUSSION_MODEL"
    )
    engine, _, _ = demo_targets
    queue = "bwd-draft-live-" + uuid4().hex
    monkeypatch.setenv("BWD_DISCUSSION_QUEUE", queue)
    monkeypatch.setenv("BWD_DISCUSSION_DIR", str(tmp_path / "sessions"))
    tree = s8_repos.root / GENERIC
    baseline = "# Build notes\n\n## Legacy modules\nRun the regular build.\n\n" + OTHER
    (tree / NOTE).write_text(baseline)
    git(tree, "commit", "-qam", "Synthetic module rules for formal draft review")
    git(tree, "push", str(s8_repos.root / (GENERIC + ".git")), "HEAD:main", "HEAD:refs/bwd/seed")
    with Session(engine) as db, db.begin():
        task(db, "synthetic-draft-review", fp="The legacy module reports a class version mismatch.")
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        c = card(db, "synthetic-draft-review")
        c.evidence_refs = [{"kind": "round", "round_no": 1}]
        evidence = c.card_id
    with (
        TestClient(create_app(), headers={"x-bwd-user": "reviewer"}) as http,
        (tmp_path / "worker.log").open("w") as log,
    ):
        proposal = checked(
            manual(
                http,
                s8_repos,
                NOTE,
                repo=GENERIC,
                evidence_card_ids=[evidence],
                revision_reason="合成旧模块构建规则",
                change=lambda text: text.replace(
                    "Run the regular build.", "Check every legacy build."
                ),
            )
        )
        scope = {"skill_id": proposal["skill_id"], "week_key": WEEK}
        discussion = API + "/discussions/proposal/" + proposal["proposal_id"]
        env = os.environ.copy() | {
            "BWD_DATABASE_URL": engine.url.render_as_string(hide_password=False)
        }
        worker = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "celery",
                "-A",
                "bwd.apps.worker.main:app",
                "worker",
                "--pool=solo",
                "--concurrency=1",
                "--without-gossip",
                "--without-mingle",
                "--hostname",
                queue + "@%h",
                "-Q",
                queue,
            ],
            cwd=ROOT / "backend",
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )

        def send(kind, message):
            page = checked(http.get(discussion, params=scope))
            ref = next(r["ref"] for r in page["references"] if r["ref"].startswith("round:"))
            turn = checked(
                http.post(
                    discussion + "/turns",
                    params=scope,
                    json={
                        "kind": kind,
                        "text": message,
                        "expected_version": page["evidence_version"],
                        "client_id": uuid4().hex,
                        "references": [ref],
                    },
                )
            )
            deadline = time.monotonic() + 220
            while time.monotonic() < deadline:
                row = next(
                    t
                    for t in checked(http.get(discussion, params=scope))["turns"]
                    if t["turn_id"] == turn["turn_id"]
                )
                if row["state"] not in ("queued", "running"):
                    assert row["state"] == "completed", row["error"]
                    return row
                assert worker.poll() is None
                time.sleep(1)
            raise TimeoutError("Model-backed review turn did not finish")

        try:
            turns = [
                send("question", "引用现场记录，说明还需核实什么。"),
                send("constraint", CONDITION),
                send("draft", "比较两个选择，按上轮约束对目标文件作最小修改并引用现场记录。"),
            ]
        finally:
            worker.terminate()
            try:
                worker.wait(timeout=12)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()
        draft = turns[-1]
        url = API + "/drafts/" + draft["turn_id"]
        preview = checked(http.get(url, params=scope))
        assert (
            preview["can_apply"]
            and preview["replacement_diff"]
            and draft["constraints"] == [CONDITION]
        )
        pushed = checked(http.post(url + "/apply", params=scope, json=preview["expected"]))
        assert checked(http.post(url + "/apply", params=scope, json=preview["expected"])) == pushed
        assert (
            pushed["diff"] == draft["diff"]
            and pushed["turn_id"] == draft["turn_id"]
            and pushed["revision"] == 2
        )
        assert [
            r["turn_id"]
            for r in checked(
                http.get(API + "/proposals/" + proposal["proposal_id"] + "/revisions", params=scope)
            )
        ] == [draft["turn_id"], None]
        from bwd.apps.bootstrap import build_kb_git
        from bwd.kernel.settings import Settings

        repo = build_kb_git(Settings())
        with repo.open_worktree(GENERIC, pushed["base"]) as checkout:
            repo.apply_diff(checkout, pushed["diff"], [NOTE])
            after = (checkout / NOTE).read_text()
            assert (
                after.endswith(OTHER)
                and "legacy-compat" in after
                and "11" in after.removesuffix(OTHER)
            )
        with Session(engine) as db:
            receipt = db.get_one(S8CheckReceipt, pushed["s8a_receipt_id"])
            assert (
                receipt.stage == "s8a"
                and receipt.check_summary_json["diff_sha256"] == pushed["diff_sha256"]
            )
            assert receipt.check_summary_json.get("passed") and not receipt.blocking_error
        evidence_dir = ROOT / ".local_runtime/ticket-19"
        evidence_dir.mkdir(parents=True, exist_ok=True)
        output = {
            "synthetic": True,
            "model": draft["model_name"],
            "worker_pid": worker.pid,
            "turns": [
                {k: t[k] for k in ("turn_id", "kind", "citations", "continuity", "model_name")}
                for t in turns
            ],
            "constraint": CONDITION,
            "source_turn": pushed["turn_id"],
            "proposal": pushed["proposal_id"],
            "revision": 2,
            "s8a_receipt_id": pushed["s8a_receipt_id"],
            "s8a_passed": True,
            "base": pushed["base"],
            "draft_sha256": pushed["diff_sha256"],
            "draft": pushed["diff"],
            "changed_files": pushed["paths"],
            "other_modules_unchanged": True,
            "idempotent_retry": True,
        }
        (evidence_dir / "live-review.json").write_text(
            json.dumps(output, ensure_ascii=False, indent=2) + "\n"
        )
