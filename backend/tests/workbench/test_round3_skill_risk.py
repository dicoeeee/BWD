"""Multi-entry hygiene in both S8 stages and order-independent enterprise risk."""

import json

import pytest
from rework11_fixtures import new_file, reviewer, s8_repos, snapshot
from s8_fixtures import ENTERPRISE, GENERIC, GUIDE, WB, checked, manual, patch, review, verify

from bwd.domains.workbench._internal import s8_checks

__all__ = ["s8_repos", "reviewer"]

RUNNER = s8_checks.SKILL + "/scripts/verify-entry"


@pytest.mark.parametrize(
    "marker",
    ["# MR-only", "# 仅适用于 MR", 'echo "$CI_MERGE_REQUEST_IID"'],
    ids=["english", "chinese", "unguarded-variable"],
)
def test_multi_entry_hygiene_blocks_s8a_and_legacy_approval_at_s8b(reviewer, monkeypatch, marker):
    script = "#!/bin/sh\n" + marker + "\n"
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
    snapshot("multi-entry-build", creation, merged, listed)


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
