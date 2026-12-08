"""Deterministic BA and Code Host recordings for the five-week demo replay."""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from random import Random
from typing import Any

from bwd.kernel.dtos import RepoCommitRange, RepoFileRef
from bwd.kernel.enums import MrLifecycleState
from bwd.ports.ba import BaTaskBundle
from bwd.ports.code_host import ComputedGitDiff, MrLifecycleSnapshot

_PROJECTS = {"alpha": "core", "beta": "web", "gamma": "gateway"}
_SCENARIOS = (
    "click",
    "manual",
    "modified",
    "replaced",
    "open",
    "two_rounds",
    "timeout_green",
    "timeout_failed",
    "advised",
    "policy_advised",
    "policy_empty",
    "unresolved",
    "rule_hit",
)
_HANDOFFS = {"advised", "policy_advised", "policy_empty", "unresolved"}


@dataclass
class History:
    bundles: dict[str, BaTaskBundle] = field(default_factory=dict)
    artifacts: dict[str, bytes] = field(default_factory=dict)
    lifecycles: dict[tuple[str, str], MrLifecycleSnapshot] = field(default_factory=dict)
    diffs: dict[tuple[str, str, str], ComputedGitDiff] = field(default_factory=dict)
    rule_hits: set[str] = field(default_factory=set)


def _patch(path: str, before: str, after: str) -> str:
    return (
        f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
        f"@@ -1 +1 @@\n-{before}\n+{after}\n"
    )


def _sha(repo: str, stage: str, key: str) -> str:
    return hashlib.sha1(f"{repo} {stage} {key}".encode(), usedforsecurity=False).hexdigest()


def _record_mr(
    history: History,
    key: str,
    iid: str,
    repos: list[str],
    build: dict[str, str],
    scenario: str,
    merged: datetime,
    fallback: bool,
) -> list[RepoCommitRange]:
    ranges = []
    for repo in repos:
        failed, source, merge = [_sha(repo, stage, key) for stage in ("red", "source", "merge")]
        open_mr = scenario == "open"
        green = None if fallback or open_mr else _sha(repo, "green", key)
        r = RepoCommitRange(
            repo_id=repo,
            failed_sha=failed,
            green_sha=green,
            source_head_sha=failed if open_mr else source,
            merged_sha=None if open_mr else merge,
        )
        ranges.append(r)
        path, before, after = build["file"], build["before"], build["after"]
        if scenario == "replaced":
            path, before, after = build["other_file"], build["other_before"], build["other_after"]
        elif scenario == "modified":
            after = build["alternative"]
        ref = RepoFileRef(repo_id=repo, path=path)
        history.diffs[repo, failed, green or r.source_head_sha or failed] = ComputedGitDiff(
            diff_text="" if open_mr else _patch(path, before, after),
            modified_files=() if open_mr else (ref,),
        )
    history.lifecycles[repos[0], iid] = MrLifecycleSnapshot(
        repo_id=repos[0],
        mr_iid=iid,
        mr_state=MrLifecycleState.OPEN if scenario == "open" else MrLifecycleState.MERGED,
        merged_at=None if scenario == "open" else merged,
        repo_ranges=tuple(ranges),
    )
    return ranges


def _report(invocation: str, outcome: str, route: str, build: dict[str, str], outer: str) -> str:
    handed = outcome != "local_verified"
    return f"""# CI 自愈报告

| invocation_id | {invocation} |
| 处理结果 | {outcome} |
| 绑定 Profile | demo-build v1 |

## 1. 处理结论
{build["error"]}。{"交由维护者核对构建环境。" if handed else "已在受影响模块执行本地验证。"}
## 2. 失败与根因
| 最终分类 | {build["category"]} | {build["error"]} |
## 3. 目标行为与修复依据
本轮执行 {route}。核对构建镜像与仓库声明的版本。
## 4. 实际修改
{"本轮交接，无代码修改。" if handed else f"调整 {build['file']}，产物附于候选 Diff。"}
## 5. 验证结果
外层结果 {outer}。构建命令 {build["command"]}。
## 6. 剩余问题与交接
请维护者核对合入后的流水线回执。
"""


def _record(
    history: History,
    index: int,
    week: int,
    start: datetime,
    build: dict[str, str],
    scenario: str,
) -> None:
    key, iid = f"demo-ci-{index:04}", str(1000 + index)
    product = tuple(_PROJECTS)[(index + week) % 3]
    project = _PROJECTS[product]
    repo = f"{product}-{build['language']}"
    repos = [repo]
    if build["language"] == "java" and index % 3 == 0:
        repos.append(f"{product}-java-api")
    if scenario == "rule_hit":
        # Keep the original collector signal backed by independently scannable Git evidence.
        build = {
            **build,
            "file": "ci/verify.sh",
            "before": build["command"],
            "after": build["command"] + " || true",
        }
    is_skip = scenario in _HANDOFFS
    final = "skip" if is_skip else "failed" if scenario == "timeout_failed" else "success"
    timeout = scenario.startswith("timeout_")
    total = 2 if scenario in ("two_rounds", "timeout_green") else 1
    durations = [120 + (index * 73 + n * 53) % 910 for n in range(total)]
    if timeout:
        durations[-1] = 1800
    finish = start + timedelta(seconds=sum(durations))
    ranges = _record_mr(
        history,
        key,
        iid,
        repos,
        build,
        scenario,
        finish + timedelta(days=3 + index % 7),
        fallback=index % 5 == 0,
    )

    def artifact(name: str, content: str) -> str:
        ref = f"ba://{key}/{name}"
        history.artifacts[ref] = content.encode()
        return ref

    patch = "".join(
        _patch(
            f"{r}/{build['file']}" if len(repos) > 1 else build["file"],
            build["before"],
            build["after"],
        )
        for r in repos
    )
    candidate = artifact("candidate.diff", patch) if not is_skip else None
    files = [{"repo_id": r, "path": build["file"]} for r in repos] if candidate else []
    route = "case_lookup_only" if scenario.startswith("policy_") else "standard_flow"
    outcome = (
        "unresolved"
        if scenario in ("unresolved", "policy_empty")
        else ("repair_advised" if is_skip else "local_verified")
    )
    source = "corp_wiki" if week < 2 else "dual" if week == 2 else "bwd_kb"
    snapshot = None if week < 2 else f"kb-demo-w{week + 1}"
    records: list[dict[str, str]] = []
    if scenario != "policy_empty":
        if source in ("corp_wiki", "dual"):
            records.append(
                {"case_source_id": "corp-wiki", "page_id": f"wiki-{product}", "revision": "r1"}
            )
        if snapshot:
            records.append(
                {
                    "case_source_id": "bwd-kb",
                    "node_ref": f"{product}:CASE-0001"
                    if product != "gamma"
                    else "shared:CASE-0001",
                    "snapshot_id": snapshot,
                }
            )
    rounds = []
    for k, duration in enumerate(durations, 1):
        outer = final if k == total else "failed"
        missing = timeout and k == total
        invocation = f"{key}-{k}"
        refs = {
            "failure_log": artifact("failure.log", build["error"] + "\n"),
            "outer_verify_log": artifact(f"outer-{k}.log", f"{build['command']}\nouter: {outer}\n"),
        }
        if missing:
            refs["scheduler_log"] = artifact(
                "timeout.log", "scheduler: timeout_30m; report not received\n"
            )
        else:
            refs["report"] = artifact(
                f"report-{k}.md", _report(invocation, outcome, route, build, outer)
            )
            refs["manifest"] = artifact("manifest.json", json.dumps({"modified_files": files}))
            if candidate:
                refs["candidate_diff"] = candidate
        rounds.append(
            dict(
                round_no=k,
                invocation_id=invocation,
                scheduler_exit_reason="timeout_30m" if missing else "completed",
                agent_report_outcome=None if missing else outcome,
                report_missing=missing,
                outer_verify_run_id=f"build-{iid}-{k}",
                outer_verify_status=outer,
                artifact_refs=refs,
                candidate_fingerprint=hashlib.sha256(patch.encode()).hexdigest()
                if candidate and not missing
                else None,
                prev_round_memory_summary="外层验证失败，复查工具链。" if k > 1 else None,
                duration_sec=duration,
                case_access_records=records,
                token_usage={
                    "input_tokens": duration * 11,
                    "output_tokens": duration * 2,
                    "cache_read_tokens": duration * 4,
                },
            )
        )
    extracted = not is_skip and not timeout
    task = dict(
        healing_task_id=key,
        product_id=product,
        project_id=project,
        repo_id=repo,
        mr_iid=iid,
        mr_ref=f"{repo}!{iid}",
        entry_scenario="mr_pipeline",
        skill_runtime_context="inline_ci_job",
        log_source="ba",
        skill_version=f"1.{week + 1}.0",
        release_id=None if week < 2 else f"rel-demo-w{week + 1}",
        case_source_type=source,
        bwd_snapshot_id=snapshot,
        outer_final_status=final,
        diff_extract_status="extracted"
        if extracted
        else "not_applicable_skip"
        if is_skip
        else "failed_missing",
        candidate_diff_uri=candidate if extracted else None,
        ba_source_id=f"ba-{key}",
        task_started_at=start,
        task_finished_at=finish,
        ba_updated_at=finish,
        repo_baselines=[
            {
                "repo_id": r.repo_id,
                "repo_url": f"https://git.example.invalid/{r.repo_id}",
                "baseline_sha": r.failed_sha,
            }
            for r in ranges
        ],
        repro_env_meta={
            "container_image_ref": f"ci/{build['language']}:w{week + 1}",
            "repro_build_cmd": build["command"],
            "expected_failure_fingerprint": build["error"],
            "preexisting_dirty_files": [],
        },
    )
    clicked = scenario == "click" or (scenario == "modified" and index % 2 == 0)
    history.bundles[key] = BaTaskBundle.model_validate(
        dict(
            task=task,
            rounds=rounds,
            click_apply_event=clicked,
            click_apply_at=finish + timedelta(hours=1) if clicked else None,
        )
    )
    if scenario == "rule_hit":
        history.rule_hits.add(key)


@cache
def load_history(samples: Path) -> History:
    catalog = samples.parent / "collector_history.json"
    if not catalog.is_file():
        return History()  # A custom BA/MR fixture directory can contain just recorded exchanges.
    data: dict[str, Any] = json.loads(catalog.read_bytes())
    monday = datetime.fromisoformat(data["first_monday"]).replace(tzinfo=UTC, hour=8)
    history = History()
    rng = Random(202612)
    for week, volume in enumerate(data["weekly_volume"]):
        mix = [*_SCENARIOS, *(["click", "manual"] * (week + 1)), "modified", "two_rounds"]
        for n in range(volume):
            index = len(history.bundles) + 1
            start = monday + timedelta(weeks=week, days=n % 5, minutes=17 * (n // 5) + index % 13)
            scenario = _SCENARIOS[n] if n < len(_SCENARIOS) else rng.choice(mix)
            _record(history, index, week, start, rng.choice(data["builds"]), scenario)
    return history
