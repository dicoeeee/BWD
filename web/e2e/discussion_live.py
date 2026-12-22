"""Opt-in real ACP acceptance with one synthetic task, an isolated queue and a disposable DB."""

import json
import os
import re
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from runtime_resources import created, disposable_database, local_bucket, upgrade
from verify import child, wait_for
from workbench_fixtures import pattern, task
from bwd.apps.bootstrap import build_kb_git, build_storage
from bwd.kernel.models import (
    AttributionCard,
    HealingRound,
    Skill,
    WorkbenchDiscussionTurn,
)
from bwd.kernel.settings import ROOT, Settings

SKILL, PATTERN = "review-sample", "synthetic-jdk"
PATH = "skills/sample/SKILL.md"
LEGACY = "## Legacy modules\nRun the regular build for this module family."
OTHER = "## Other modules\nUse the standard build image and run the regular build.\n"
BEFORE = "# Build\n\n" + LEGACY + "\n\n" + OTHER
CONSTRAINT = "旧模块中，只有带 legacy-compat 标记的模块必须固定使用 Java 11。其余模块和文件中的 Other modules 段落保持原流程。"


def prepare(engine, work):
    source = work / "source"
    source.mkdir()
    (source / PATH).parent.mkdir(parents=True)
    (source / PATH).write_text(BEFORE)

    def git(*args):
        subprocess.run(
            ["git", "-C", str(source), *args], check=True, capture_output=True
        )

    git("init", "-q", "--template=", "-b", "main")
    git("add", "--", PATH)
    git(
        "-c",
        "user.name=BWD Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-qm",
        "Synthetic build fixture",
    )
    (work / "repos").mkdir()
    git("clone", "--bare", str(source), str(work / "repos/sample.git"))
    with Session(engine) as db, db.begin():
        db.add(
            Skill(
                skill_id=SKILL,
                display_name="合成研判样例",
                platform_a_name=SKILL,
                git_repo_id="sample",
                skill_dir="skills/sample",
                verified_ref="refs/heads/main",
                supported_entry_scenarios=["mr_pipeline"],
            )
        )
        db.flush()
        issue = pattern(db, PATTERN, category="build/toolchain")
        issue.skill_id = SKILL
        issue.title = "旧模块的编译目标与既有镜像不一致"
        t = task(
            db,
            "synthetic-ci",
            rounds=1,
            fp="一项旧模块任务升级构建镜像后，加载已编译类时出现 class file version mismatch；其余模块运行成功。",
        )
        t.skill_id = SKILL
        t.case_source_type = "unqueried"
        rd = db.get_one(HealingRound, (t.healing_task_id, 1))
        rd.report_missing = False
        db.add(
            AttributionCard(
                card_id="synthetic-card",
                healing_task_id=t.healing_task_id,
                pattern_id=PATTERN,
                primary_category="build/toolchain",
                disposition_verdict="repair_failed",
                attribution_type="rule_defect",
                root_cause="旧模块与目标镜像 JDK 不一致",
                correct_approach="验证兼容范围",
                improvement_target={"layer": "generic_skill"},
                error_fingerprint="fixture-jdk",
                confidence="medium",
                evidence_refs=[{"kind": "round", "round_no": 1}],
            )
        )
        return t.task_started_at.strftime("%G-W%V")


def exercise(engine, work, model, bucket):
    week = prepare(engine, work)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    queue = "bwd-live-" + uuid4().hex
    env = dict(
        os.environ,
        BWD_DATABASE_URL=engine.url.render_as_string(hide_password=False),
        BWD_STORAGE_BUCKET=bucket,
        BWD_API_PORT=str(port),
        BWD_API_HOST="127.0.0.1",
        BWD_DISCUSSION_QUEUE=queue,
        BWD_DISCUSSION_MODE="icode",
        BWD_DISCUSSION_MODEL=model,
        BWD_DISCUSSION_DIR=str(work / "sessions"),
        BWD_DEMO_GIT_DIR=str(work / "repos"),
        BWD_LOG_LEVEL="WARNING",
    )
    url = f"http://127.0.0.1:{port}"
    subject = "/api/v1/workbench/discussions/pattern/" + PATTERN
    with ExitStack() as stack:
        log = stack.enter_context((work / "services.log").open("w"))
        api = stack.enter_context(
            child(
                sys.executable,
                "-m",
                "bwd.apps.api.main",
                cwd=ROOT / "backend",
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        )
        wait_for(api, url + "/readyz")
        http = stack.enter_context(
            httpx.Client(
                base_url=url,
                headers={"X-BWD-User": "reviewer"},
                params={"skill_id": SKILL, "week_key": week},
                trust_env=False,
                timeout=30,
            )
        )

        def result(response):
            response.raise_for_status()
            return response.json()

        def get():
            return result(http.get(subject))

        def send(kind, message):
            view = get()
            body = dict(
                kind=kind,
                text=message,
                expected_version=view["evidence_version"],
                client_id=uuid4().hex,
                references=[view["references"][0]["ref"]],
            )
            turn = result(http.post(subject + "/turns", json=body))
            assert (
                result(http.post(subject + "/turns", json=body))["turn_id"]
                == turn["turn_id"]
            )
            return turn["turn_id"]

        def wait(turn, expected="completed"):
            deadline = time.monotonic() + 210
            while time.monotonic() < deadline:
                row = next(t for t in get()["turns"] if t["turn_id"] == turn)
                if row["state"] in ("completed", "interrupted"):
                    assert row["state"] == expected, row["error"]
                    return row
                time.sleep(1)
            raise TimeoutError("Discussion worker did not complete the turn")

        def worker(*, disconnected=False):
            return child(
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
                "-Q",
                queue,
                "--hostname",
                uuid4().hex + "@%h",
                cwd=ROOT / "backend",
                env=env
                | (
                    {"BWD_ICODE_BIN": str(work / "disconnected-peer")}
                    if disconnected
                    else {}
                ),
                stdout=log,
                stderr=subprocess.STDOUT,
            )

        with worker() as first:
            a = wait(send("question", "引用提供的现场日志，说明它支持什么判断。"))
            b = wait(send("constraint", CONSTRAINT))
            first_pid = first.pid
        with worker() as second:
            c = wait(
                send(
                    "draft",
                    "引用现场记录、比较两种改法，按我上一轮的约束只修改必要的段落，给出最小草案。",
                )
            )
            second_pid = second.pid
        assert (
            first_pid != second_pid and b["continuity"] == c["continuity"] == "resumed"
        )
        cfg = Settings(demo_git_dir=work / "repos")
        git = build_kb_git(cfg)
        with git.open_worktree("sample", c["base"]) as target:
            git.apply_diff(target, c["diff"], [PATH])
            after = (target / PATH).read_text()
            legacy, delim, other = after.partition("## Other modules\n")
            assert (
                after.startswith("# Build\n\n## Legacy modules\n")
                and delim + other == OTHER
            )
            assert "legacy-compat" in legacy and re.search(
                r"(?:Java|JDK)[\s`-]*11\b", legacy, re.I
            )
            assert c["constraints"] == [CONSTRAINT] and c["citations"] == [
                "round:synthetic-ci/1"
            ]
        with worker(disconnected=True):
            unknown = send("question", "重建后请指出旧模块必须保留的兼容条件。")
            failed = wait(unknown, "interrupted")
        with Session(engine) as db:
            stored = db.scalars(
                select(WorkbenchDiscussionTurn).order_by(
                    WorkbenchDiscussionTurn.ordinal
                )
            ).all()
            assert (
                len(stored) == 4
                and stored[0].result["external"] == stored[2].result["external"]
            )
            session = stored[0].result["external"]
            lost = work / "sessions" / stored[2].result["workspace"] / "work"
            lost.rename(lost.with_name("removed-workspace"))
        with worker(), socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            web_port = sock.getsockname()[1]
            sock.close()
            web = ROOT / "web"
            dist = work / "review-ui"
            subprocess.run(
                [web / "node_modules/.bin/vite", "build", "--outDir", dist],
                cwd=web,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
            preview = stack.enter_context(
                child(
                    web / "node_modules/.bin/vite",
                    "preview",
                    "--outDir",
                    dist,
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(web_port),
                    "--strictPort",
                    cwd=web,
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
            )
            address = f"http://127.0.0.1:{web_port}"
            wait_for(preview, address + "/readyz")
            location = f"{address}/workbench?skill_id={SKILL}&owner_skill={SKILL}&tab=discussion&pattern_id={PATTERN}&week_key={week}"
            browser = subprocess.run(
                ["node", web / "e2e/discussion_recovery.cjs", location],
                cwd=web,
                env=env,
                text=True,
                stdout=subprocess.PIPE,
                check=True,
            )
            metrics = json.loads(browser.stdout)
            recovered = wait(unknown)
        assert (
            recovered["continuity"] == "rebuilt"
            and "11" in recovered["answer"]
            and len(get()["turns"]) == 4
        )
        return {
            "adapter": "iCode ACP",
            "model_profile": model,
            "synthetic": True,
            "discussion_id": get()["discussion_id"],
            "external_session_prefix": session[:10],
            "worker_restart": [first_pid, second_pid],
            "turns": [
                {
                    k: v
                    for k, v in row.items()
                    if k
                    in (
                        "turn_id",
                        "kind",
                        "state",
                        "citations",
                        "continuity",
                        "answer",
                        "model_name",
                    )
                }
                for row in (a, b, c, recovered)
            ],
            "initial_interruption": failed["error"],
            "browser_recovery": metrics,
            "verified_scope": {
                "only_legacy_compat": True,
                "other_modules_unchanged": True,
                "constraint_repeated_in_draft_request": False,
            },
            "draft": c["diff"],
            "repo": c["repo"],
            "base": c["base"],
            "applied_files": [PATH],
        }


if __name__ == "__main__":
    model = os.environ["BWD_DISCUSSION_MODEL"]
    if os.environ.get("BWD_DISCUSSION_MODE") != "icode":
        raise SystemExit(
            "Set BWD_DISCUSSION_MODE=icode for this explicit model-backed check"
        )
    with (
        TemporaryDirectory(
            dir=ROOT / ".local_runtime", prefix="discussion-live-"
        ) as tmp,
        disposable_database(prefix="bwd_discussion") as engine,
    ):
        upgrade(engine)
        cfg = Settings(storage_bucket="bwd-live-" + uuid4().hex)
        with local_bucket(build_storage(cfg).client, cfg):
            summary = exercise(engine, Path(tmp), model, cfg.storage_bucket)
    created.verify_cleanup()
    summary["cleanup"] = "verified"
    out = ROOT / ".local_runtime/ticket-18/live-acceptance.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(
        "Real ACP, restarted worker, four turns, applied draft, rebuilt context and database cleanup verified."
    )
