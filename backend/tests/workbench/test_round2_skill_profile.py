import json

import pytest
from rework11_fixtures import new_file, publish_files, reviewer, s8_repos, snapshot
from s8_fixtures import ENTERPRISE, GENERIC, PROFILE, checked, manual, review, verify

from bwd.domains.workbench._internal import s8_checks

__all__ = ["s8_repos", "reviewer"]
PROJECT = "projects/alpha/core/" + PROFILE
ENTRIES = "entry_scenario: mr_pipeline | local_compile | local_log_download\n"


def test_neutral_entry_reference_can_be_approved_and_packaged(reviewer, s8_repos):
    path = s8_checks.SKILL + "/references/entry-scenarios.md"
    body = "# 可用入口\n\n" + ENTRIES
    creation = new_file(reviewer, GENERIC, path, body)
    p = checked(creation)
    assert p["status"] == "pending_review", p["blocking_error"]
    approval = review(reviewer, p)
    checked(approval)
    merged = verify(reviewer, p)
    r = checked(merged)
    files = s8_repos.host.read_tree(GENERIC, r["candidate_commit"])
    assert files["bundle/references/entry-scenarios.md"].content.decode() == body
    snapshot("neutral-entries", creation, approval, merged)


@pytest.mark.parametrize(
    "content",
    [
        "- `mr_pipeline` — 合并请求\n- `local_compile` — 本地构建\n",
        'supported = ["local_log_download", "mr_pipeline"]',
        "支持三种入口：mr_pipeline、local_compile、local_log_download。",
        "入口必须为以下之一：mr_pipeline 或 local_compile。",
        "Allowed entry scenarios: mr_pipeline or local_compile.\n",
    ],
)
def test_entry_lists_are_neutral(tmp_path, content):
    skill = tmp_path / s8_checks.SKILL
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("诊断")
    (skill / "reference").write_text(content)
    s8_checks.check_generic(tmp_path, tmp_path)


@pytest.mark.parametrize(
    "name,content,encoding",
    [
        ("runner.bash", ENTRIES + '[ "$entry_scenario" = mr_pipeline ] || exit 1\n', "utf-8"),
        ("runner", ENTRIES + 'if [ "$entry_scenario" != mr_pipeline ]; then exit 2; fi\n', "utf-8"),
        ("run.py", ENTRIES + 'assert entry_scenario == "mr_pipeline"\n', "utf-8"),
        ("rules.md", "必须在 MR 中运行。\n" + ENTRIES, "gb18030"),
        ("rules.txt", ENTRIES + "The runner requires mr_pipeline.", "utf-16"),
        ("policy", ENTRIES + "仅允许 mr_pipeline，local_compile 时终止。", "utf-8"),
        ("profile", ENTRIES + "entry_scenario: mr_pipeline\n", "utf-8"),
        ("verify", ENTRIES + ': "${CI_MERGE_REQUEST_IID:?required}"\n', "utf-8"),
    ],
)
def test_local_examples_do_not_mask_real_mr_constraints(tmp_path, name, content, encoding):
    skill = tmp_path / s8_checks.SKILL
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("诊断")
    (skill / name).write_bytes(content.encode(encoding))
    with pytest.raises(ValueError, match="MR-only"):
        s8_checks.check_generic(tmp_path, tmp_path)


@pytest.mark.parametrize(
    "mode", ["create", "add-leaf", "remove-leaf", "description", "change-route"]
)
def test_project_risk_uses_the_inherited_effective_policy(reviewer, s8_repos, mode):
    root = json.loads((s8_repos.root / ENTERPRISE / PROFILE).read_bytes())
    old = list(root["categories"])
    redundant = old[0] | {"code": "build/dependency", "description": "依赖解析"}
    if mode == "remove-leaf":
        old = old + [redundant]
    if mode != "create":
        publish_files(s8_repos, {PROJECT: json.dumps({"categories": old}) + "\n"}, verified=True)
    rows = [c | {"description": c["description"] + "（项目说明）"} for c in old]
    if mode == "add-leaf":
        rows.append(redundant)
    if mode == "remove-leaf":
        rows.pop()
    if mode == "change-route":
        rows[0]["expected_route"] = "policy_ban"
    content = json.dumps({"categories": rows}, ensure_ascii=False, indent=2) + "\n"
    response = (
        new_file(reviewer, ENTERPRISE, PROJECT, content)
        if mode == "create"
        else manual(reviewer, s8_repos, PROJECT, change=lambda _: content)
    )
    p = checked(response)
    assert p["status"] == "pending_review", p["blocking_error"]
    assert (p["modifies_profile_disposition"], p["risk_level"]) == (
        (True, "high") if mode == "change-route" else (False, "medium")
    )
    assert p["affected_eval_sample_ids"] == [] and p["policy_migrations"] == []
    if mode == "create":
        approval = review(reviewer, p)
        checked(approval)
        merged = verify(reviewer, p)
        assert checked(merged)["policy_migrations"] == []
        snapshot("inherited-project-profile", response, approval, merged)


@pytest.mark.parametrize(
    "text,blocked",
    [
        ("仅支持mr_pipeline、local_compile这两种入口。", False),
        ("Supported inputs must be mr_pipeline, local_compile, or local_log_download.", False),
        ("Only mr_pipeline, local_compile is rejected.", True),
        ("mr_pipeline is the only supported entry, even on local_compile.", True),
        ("仅可在 mr_pipeline 环境运行。", True),
        ("if scenario != 'mr_pipeline':\n    sys.exit(2)\n", True),
        ("if scenario == 'mr_pipeline':\n    run_mr()\nelse:\n    run_local()\n", False),
        ("Entry must be mr_pipeline or mr_pipeline.", True),
        (ENTRIES + "These tools are not MR-only and do not require mr_pipeline.", False),
        (ENTRIES + "通用工具不依赖 MR，也并非仅适用于 MR。", False),
        (ENTRIES + "The selected entry_scenario must equal mr_pipeline.", True),
        (ENTRIES + "仅在 mr_pipeline 下执行。", True),
        (ENTRIES + "Not MR-only in theory. This script requires mr_pipeline.", True),
        (ENTRIES + "This workflow runs only on mr_pipeline.", True),
        (ENTRIES + "This command is restricted to mr_pipeline.", True),
        (ENTRIES + 'case_id="${CI_MERGE_REQUEST_IID:-local}"\n', False),
        (ENTRIES + '[ -n "${CI_MERGE_REQUEST_IID:-}" ] || exit 1\n', True),
        ('case "$entry" in\n mr_pipeline) run ;;\n *) exit 1 ;;\nesac\n', True),
    ],
)
def test_entry_constraints_are_scoped_to_their_own_statement(tmp_path, text, blocked):
    skill = tmp_path / s8_checks.SKILL
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("诊断")
    (skill / "entry").write_text(text)
    if blocked:
        with pytest.raises(ValueError, match="MR-only"):
            s8_checks.check_generic(tmp_path, tmp_path)
    else:
        s8_checks.check_generic(tmp_path, tmp_path)


def test_neutral_project_profile_sets_medium_risk_in_a_mixed_proposal(reviewer, s8_repos):
    import difflib

    from s8_fixtures import GUIDE, patch

    tree = s8_repos.root / ENTERPRISE
    guide = (tree / GUIDE).read_text()
    profile = (tree / PROFILE).read_text()
    added = difflib.unified_diff([], profile.splitlines(True), "/dev/null", "b/" + PROJECT)
    p = checked(
        manual(
            reviewer,
            s8_repos,
            target_files=[GUIDE, PROJECT],
            git_diff_text=patch(GUIDE, guide, guide + "案例提示。\n") + "".join(added),
        )
    )
    assert p["status"] == "pending_review"
    assert not p["modifies_profile_disposition"] and p["risk_level"] == "medium"
