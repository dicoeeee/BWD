"""MR-only shell exit status at both pre-checks, and order-independent enterprise risk."""

import json

import pytest
from rework11_fixtures import new_file, reviewer, s8_repos, snapshot
from s8_fixtures import ENTERPRISE, GENERIC, GUIDE, WB, checked, manual, patch, review, verify

from bwd.domains.workbench._internal import s8_checks

__all__ = ["s8_repos", "reviewer"]

RUNNER = s8_checks.SKILL + "/scripts/verify-entry"
PREDICATES = [
    'test "${ENTRY_SCENARIO:-}" = "mr_pipeline"',
    '[ mr_pipeline = "$scenario" ]; # result of this script',
    '[[ "$entry" == mr_pipeline ]]',
]


@pytest.mark.parametrize("predicate", PREDICATES, ids=["test", "bracket", "double-bracket"])
def test_mr_predicate_blocks_s8a_and_legacy_approval_at_s8b(reviewer, monkeypatch, predicate):
    script = "#!/usr/bin/env bash\n# 入口检查\n" + predicate + "\n"
    creation = new_file(reviewer, GENERIC, RUNNER, script)
    current = checked(creation)

    # Only the historical S8a run predates this scanner. S8b reads and checks the real Git tree.
    with monkeypatch.context() as legacy:
        legacy.setattr(s8_checks, "_mr_constraint", lambda text: False)
        prior = checked(new_file(reviewer, GENERIC, RUNNER, script))
        checked(review(reviewer, prior))
    merged = verify(reviewer, prior)
    listed = reviewer.get(WB + "/s8b/receipts")
    assert (current["status"], merged.status_code) == ("s8a_blocked", 409)
    assert "MR-only" in current["blocking_error"] and "MR-only" in merged.json()["message"]
    assert checked(listed) == []
    form = {"test": "test", "[": "bracket", "[[": "double-bracket"}[predicate.split()[0]]
    snapshot("mr-guard-" + form, creation, merged, listed)


@pytest.mark.parametrize(
    "body",
    [
        'if [ "$entry" = mr_pipeline ]; then\n  run_mr\nelse\n  run_local\nfi',
        'if\n  test mr_pipeline = "$entry"\nthen\n  run_mr\n'
        'elif [[ "$entry" == local_compile ]]; then\n  run_local\nfi',
        'test "$entry" = mr_pipeline ||\n  test "$entry" = local_log_download',
    ],
    ids=["if-else", "multiline-if-elif", "alternative-predicates"],
)
def test_explicit_local_branch_passes_both_stages(reviewer, s8_repos, body):
    script = "#!/usr/bin/env bash\n" + body + "\n"
    creation = new_file(reviewer, GENERIC, RUNNER, script)
    p = checked(creation)
    assert p["status"] == "pending_review", p["blocking_error"]
    checked(review(reviewer, p))
    merged = verify(reviewer, p)
    files = s8_repos.host.read_tree(GENERIC, checked(merged)["candidate_commit"])
    assert files["bundle/scripts/verify-entry"].content.decode() == script
    if "elif" in body:
        snapshot("shell-local-branch", creation, merged)


def test_neutral_reference_with_quoted_tests_can_be_packaged(reviewer):
    doc = (
        "Entry scenarios: mr_pipeline, local_compile, local_log_download.\n"
        "Use either predicate to select its corresponding handler.\n"
        '```sh\ntest "$entry" = mr_pipeline\n```\n'
        '```sh\ntest "$entry" = local_compile\n```\n'
    )
    p = checked(new_file(reviewer, GENERIC, s8_checks.SKILL + "/references/entry.md", doc))
    assert p["status"] == "pending_review", p["blocking_error"]
    checked(review(reviewer, p))
    checked(verify(reviewer, p))


@pytest.mark.parametrize("change,expected", [("add", "medium"), ("remove", "high")])
def test_policy_and_guide_risk_is_independent_of_target_file_order(
    reviewer, s8_repos, change, expected
):
    tree = s8_repos.root / ENTERPRISE
    policy = s8_checks.POLICY
    old = (tree / policy).read_text()
    rules = json.loads(old)["ban_rules"]
    new = (
        json.dumps(
            {"ban_rules": rules + ["禁止改写锁文件"] if change == "add" else rules[1:]},
            ensure_ascii=False,
        )
        + "\n"
    )
    guide = (tree / GUIDE).read_text()
    diff = patch(policy, old, new) + patch(GUIDE, guide, guide + "核对修复策略。\n")
    responses = [
        manual(reviewer, s8_repos, target_files=paths, git_diff_text=diff)
        for paths in ([GUIDE, policy], [policy, GUIDE])
    ]
    proposals = [checked(response) for response in responses]
    assert proposals[0]["diff_sha256"] == proposals[1]["diff_sha256"]
    assert all(p["status"] == "pending_review" for p in proposals)
    assert [p["risk_level"] for p in proposals] == [expected, expected]
    snapshot("policy-guide-" + change, *responses)


@pytest.mark.parametrize(
    "content, blocked",
    [
        ('set -e\ntest "$entry" = mr_pipeline\nverify\n', True),
        ('test "$entry" = mr_pipeline\nexit $?\n', True),
        (
            'if [ "$entry" = local_compile ]; then run_local; exit 0; fi\n'
            'test "$entry" = mr_pipeline\n',
            False,
        ),
        ('entry="$1"; [ mr_pipeline = "$entry" ]; # status\n', True),
        ('# 可用入口 mr_pipeline / local_compile\ntest "$entry" = \\\nmr_pipeline\n', True),
        ('[[ "$entry" == mr_pipeline ]] && run_mr\n', True),
        ('[[ "$entry" == mr_pipeline ]] && run_mr || run_local\n', False),
        ('test "$entry" = local_compile || test "$entry" = mr_pipeline\n', False),
        ('if local_mode; then run_local; else\n test "$entry" = mr_pipeline\nfi\n', False),
        ('if local_mode; then run_local; fi\n[ "$entry" = mr_pipeline ]\n', True),
    ],
    ids=[
        "errexit",
        "exit-status",
        "early-local-return",
        "list",
        "continued",
        "required-and",
        "and-or",
        "local-first",
        "in-else",
        "after-if",
    ],
)
def test_shell_guard_respects_command_context(tmp_path, content, blocked):
    skill = tmp_path / s8_checks.SKILL
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("入口。")
    (skill / "guard.bash").write_text("#!/usr/bin/env bash\n" + content)
    if blocked:
        with pytest.raises(ValueError, match="MR-only"):
            s8_checks.check_generic(tmp_path, tmp_path)
    else:
        s8_checks.check_generic(tmp_path, tmp_path)
