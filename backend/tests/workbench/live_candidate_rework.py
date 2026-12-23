"""Opt-in: give the real local coding agent only the isolated plugin example."""

import json
import os

from candidate_rework_fixtures import SAMPLE, SKILL, change_run, evaluated
from plugin_evaluation_fixture import ALL_CHECKS
from rework11_fixtures import reviewer, s8_repos
from s8_fixtures import EVAL, NOTE, WB, bind, checked, review, verify

from bwd.apps import bootstrap
from bwd.apps.worker.main import run_discussion
from bwd.kernel.settings import ROOT, Settings

__all__ = ["reviewer", "s8_repos", "evaluated"]


def test_deepseek_repairs_the_returned_plugin(reviewer, evaluated, engine, monkeypatch, tmp_path):
    assert os.environ.get("BWD_DISCUSSION_MODE") == "icode" and os.environ.get(
        "BWD_DISCUSSION_MODEL"
    )
    a, b, c, template = evaluated
    batch = template["batch_run_id"]
    run = change_run(engine, batch, "failed")
    old = EVAL + "/batches/" + batch
    view = checked(reviewer.get(old + "/rework"))
    assert view["gate_status"] == "BLOCK"
    item = next(p for p in view["proposals"] if p["proposal_id"] == a["proposal_id"])
    checked(
        reviewer.post(
            old + "/return",
            json={
                "s8b_receipt_id": c["receipt_id"],
                "run_ids": [run],
                "reason": "合成插件漏跑集成测试。",
                "proposals": [{k: item[k] for k in ("proposal_id", "revision", "s8a_receipt_id")}],
            },
        )
    )
    prefix = WB + "/discussions/proposal/" + a["proposal_id"]
    scope = {"skill_id": SKILL}
    cfg = Settings(discussion_dir=tmp_path / "icode")
    runner = bootstrap.build_discussion_runner(cfg, engine=engine)
    monkeypatch.setattr(run_discussion, "apply_async", lambda *args, **kwargs: None)
    # The task fixture builds a fresh bare repo with just this named synthetic note.
    git = bootstrap.build_kb_git(cfg)
    assert (
        git.read_tree(a["target_repo"], a["base_version"])[NOTE].content == b"# Additional notes\n"
    )

    def turn(kind, text):
        source = checked(reviewer.get(prefix, params=scope))
        assert source["paths"] == [NOTE]
        evidence = next(r for r in source["references"] if r.get("run_uuid") == run)
        assert SAMPLE in evidence["text"] and evidence["batch_run_id"] == batch
        refs = [r["ref"] for r in source["references"]]
        assert set(refs) == {evidence["ref"], "proposal:" + a["proposal_id"]}
        queued = checked(
            reviewer.post(
                prefix + "/turns",
                params=scope,
                json={
                    "client_id": "live-" + kind,
                    "kind": kind,
                    "text": text,
                    "references": refs,
                    "expected_version": source["evidence_version"],
                },
            )
        )
        runner.run(checked(reviewer.get(prefix, params=scope))["discussion_id"])
        done = next(
            t
            for t in checked(reviewer.get(prefix, params=scope))["turns"]
            if t["turn_id"] == queued["turn_id"]
        )
        assert done["state"] == "completed" and evidence["ref"] in done["citations"]
        return done

    first = turn("question", "请引用评测失败样本，说明候选与基线各执行了几项测试，下一版要改什么。")
    draft = turn(
        "draft",
        "按上一轮的失败依据给出最小改动并引用该执行。"
        "只在目标 Markdown 文件末尾单独添加下面这一行，不要加列表符号或反引号，供合成插件读取：\n"
        + ALL_CHECKS,
    )
    path = WB + "/drafts/" + draft["turn_id"]
    revision = checked(
        reviewer.post(
            path + "/apply",
            params=scope,
            json=checked(reviewer.get(path, params=scope))["expected"],
        )
    )
    revised = next(
        p
        for p in checked(reviewer.get(WB + "/proposals", params=scope))
        if p["proposal_id"] == a["proposal_id"]
    )
    assert revised["revision"] == 2 and revised["s8a_receipt_id"] != a["s8a_receipt_id"]
    checked(review(reviewer, revised))
    bundle = checked(verify(reviewer, a, b))
    new = checked(
        reviewer.post(
            EVAL + "/batches",
            json=bind(template | {"batch_run_id": "live-plugin-repaired"}, bundle),
        )
    )
    corrected = change_run(engine, new["batch_run_id"], "fixed")
    final = checked(reviewer.get(EVAL + "/batches/" + new["batch_run_id"]))
    fixed = next(r for r in final["runs"] if r["run_uuid"] == corrected)
    assert final["gate_status"] == "PASS" and fixed["host_receipt"]["unit_test_count"] == 2
    assert checked(reviewer.get(old))["gate_status"] == "BLOCK"
    pins = [{p["proposal_id"]: p for p in bundle_["proposal_revisions"]} for bundle_ in (c, bundle)]
    assert pins[0][b["proposal_id"]] == pins[1][b["proposal_id"]]
    proof = dict(
        synthetic=True,
        model=draft["model_name"],
        continuity=[first["continuity"], draft["continuity"]],
        old=dict(
            batch=batch,
            gate="BLOCK",
            candidate=c["receipt_id"],
            run=run,
            tests_executed=1,
            s8a=a["s8a_receipt_id"],
        ),
        new=dict(
            batch=new["batch_run_id"],
            gate="PASS",
            candidate=bundle["receipt_id"],
            run=corrected,
            tests_executed=2,
            s8a=revision["s8a_receipt_id"],
        ),
        selected_proposal=a["proposal_id"],
        same_week=revised["week_key"],
        revision=revision["revision"],
        unchanged_approval_id=pins[1][b["proposal_id"]]["approval_id"],
        source_turn=draft["turn_id"],
        citations=draft["citations"],
        diff=revision["diff"],
    )
    evidence = ROOT / ".local_runtime/ticket-20"
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "live-rework.json").write_text(
        json.dumps(proof, indent=2, ensure_ascii=False) + "\n"
    )
