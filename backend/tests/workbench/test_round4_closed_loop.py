"""Cross-release callbacks after a merge and the exit status of optional MR diagnostics."""

import subprocess
from datetime import timedelta

import pytest
from rework11_fixtures import reviewer, s8_repos, snapshot
from s8_fixtures import GENERIC, WB, checked, manual, review, verify
from s8_fixtures import candidate as standalone_candidate
from sqlalchemy.orm import Session
from workbench_fixtures import MONDAY, WEEK, card, pattern, task

from bwd.adapters.git import git
from bwd.domains.workbench._internal import s8_checks
from bwd.domains.workbench.facade import mark_released, revert_released
from bwd.kernel.errors import ConflictError
from bwd.kernel.models import ImprovementProposal, Release

__all__ = ["s8_repos", "reviewer"]


def completed_release(engine, rid, candidate, activated):
    with Session(engine) as db, db.begin():
        db.add(
            Release(
                skill_id="ci-self-healing",
                release_id=rid,
                release_kind="standard",
                status="completed",
                target_snapshot_id=candidate["candidate_snapshot_id"],
                created_by="reviewer",
                proposal_ids=candidate["proposal_ids"],
                activated_at=activated,
            )
        )


def observation(row):
    return row["status"], row["linked_release_id"], row["observation_started_at"]


def by_id(response, field, key):
    return next(row for row in checked(response) if row[field] == key)


@pytest.mark.parametrize("src,dst", [("old", "pending"), ("pending", "old")])
def test_newer_release_after_merging_resolved_and_proposed(
    src, dst, engine, board, reviewer, s8_repos
):
    with Session(engine) as db, db.begin():
        for key in ("old", "pending"):
            pattern(db, key, fp=key)
            task(db, key, fp=key, days=-2)
        task(db, "after", fp="unrelated", days=1)
    board.run_week(WEEK)
    with Session(engine) as db, db.begin():
        for key in ("old", "pending"):
            card(db, key).pattern_id = key

    def candidate(owner):
        creation = manual(reviewer, s8_repos, pattern_id=owner, change=lambda s: s + owner + "\n")
        proposal = checked(creation)
        approval = review(reviewer, proposal)
        checked(approval)
        receipt = verify(reviewer, proposal)
        assert checked(receipt)["proposal_ids"] == [proposal["proposal_id"]]
        return creation, approval, receipt

    old = candidate("old")
    old_receipt = checked(old[-1])
    completed_release(engine, "R1", old_receipt, MONDAY)
    old_ids = old_receipt["proposal_ids"]
    mark_released("R1", old_ids, MONDAY, engine=engine)
    board.run_week("2026-W49")
    new = candidate("pending")
    new_receipt = checked(new[-1])
    new_ids = new_receipt["proposal_ids"]
    before = reviewer.get(WB + "/patterns")
    resolved = ("resolved", "R1", MONDAY.isoformat().replace("+00:00", "Z"))
    assert observation(by_id(before, "pattern_id", "old")) == resolved
    assert by_id(before, "pattern_id", "pending")["status"] == "proposed"
    merged = reviewer.post(
        WB + "/patterns/merge", json={"source_pattern_id": src, "target_pattern_id": dst}
    )
    assert observation(checked(merged)) == resolved
    duplicate = manual(reviewer, s8_repos, pattern_id=dst, week_key="2026-W50")
    assert duplicate.status_code == 409 and "observation" in duplicate.json()["message"]
    mark_released("R1", old_ids, MONDAY, engine=engine)
    replay = reviewer.get(WB + "/patterns")
    assert observation(by_id(replay, "pattern_id", dst)) == resolved

    activated = MONDAY + timedelta(weeks=2)
    completed_release(engine, "R2", new_receipt, activated)
    expected = ("released_observing", "R2", activated.isoformat().replace("+00:00", "Z"))
    reads = []
    for rid, ids, start in [
        ("R2", new_ids, activated),
        ("R2", new_ids, activated),
        ("R1", old_ids, MONDAY),
    ]:
        mark_released(rid, ids, start, engine=engine)
        patterns = reviewer.get(WB + "/patterns")
        proposals = reviewer.get(WB + "/proposals")
        assert observation(by_id(patterns, "pattern_id", dst)) == expected
        assert all(
            by_id(proposals, "proposal_id", p)["status"] == "released" for p in old_ids + new_ids
        )
        reads.extend([patterns, proposals])
    revert_released("R1", old_ids, "approved", engine=engine)
    stale_rollback = reviewer.get(WB + "/patterns")
    assert observation(by_id(stale_rollback, "pattern_id", dst)) == expected
    revert_released("R2", new_ids, "s8b_verified", engine=engine)
    rollback = reviewer.get(WB + "/patterns")
    assert observation(by_id(rollback, "pattern_id", dst)) == ("proposed", None, None)
    snapshot(
        "release-" + src + "-to-" + dst,
        *old,
        *new,
        before,
        merged,
        duplicate,
        replay,
        *reads,
        stale_rollback,
        rollback,
        release_replay_order=["R1", "R2", "R2", "R1"],
    )


@pytest.mark.parametrize("prior_id,start", [("R1", None), (None, MONDAY)])
def test_resolved_without_complete_binding_keeps_release_guard(
    reviewer, s8_repos, engine, prior_id, start
):
    receipt = standalone_candidate(reviewer, s8_repos)
    pid = receipt["proposal_ids"][0]
    with Session(engine) as db, db.begin():
        owner = pattern(db, "incomplete", status="resolved")
        owner.linked_release_id, owner.observation_started_at = prior_id, start
        db.flush()
        db.get_one(ImprovementProposal, pid).pattern_id = owner.pattern_id
    later = MONDAY + timedelta(weeks=2)
    completed_release(engine, "R2", receipt, later)
    with pytest.raises(ConflictError, match="no proposal awaiting release"):
        mark_released("R2", [pid], later, engine=engine)
    proposals = reviewer.get(WB + "/proposals")
    assert by_id(proposals, "proposal_id", pid)["status"] == "s8b_verified"


RUNNER = s8_checks.SKILL + "/scripts/check-entry"
BASE = """#!/bin/sh
# Shell options
entry=$1

check_common() {
    test -n "$entry"
    echo common
}

# Entry diagnostics
check_common
"""
LOG = '[ "$entry" = mr_pipeline ] && echo "MR diagnostics"'


@pytest.mark.parametrize("split_changes", [False, True], ids=["s8a-then-s8b", "s8b-merged"])
def test_optional_mr_diagnostic_with_errexit(split_changes, reviewer, s8_repos, tmp_path):
    tree = s8_repos.root / GENERIC
    path = tree / RUNNER
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(BASE)
    git(tree, "add", RUNNER)
    git(tree, "commit", "-qm", "Test fixture with shared entry validation")
    git(
        tree,
        "push",
        str(s8_repos.root / (GENERIC + ".git")),
        "HEAD:refs/heads/main",
        "HEAD:refs/bwd/seed",
    )

    strict = BASE.replace("# Shell options", "set -e")
    diagnostic = BASE.replace("# Entry diagnostics", LOG)
    combined = strict.replace("# Entry diagnostics", LOG)
    script = tmp_path / "check-entry"
    script.write_text(combined)
    runs = {}
    for entry in ("mr_pipeline", "local_compile", "local_log_download"):
        run = subprocess.run(
            ["/bin/sh", str(script), entry], capture_output=True, text=True, timeout=5
        )
        assert run.returncode == 0, run.stderr
        assert run.stdout.splitlines() == (
            ["MR diagnostics", "common"] if entry == "mr_pipeline" else ["common"]
        )
        runs[entry] = {"exit_code": run.returncode, "stdout": run.stdout}

    approved, requests = [], []
    for content in [strict, diagnostic] if split_changes else [combined]:
        creation = manual(
            reviewer, s8_repos, RUNNER, repo=GENERIC, change=lambda _, new=content: new
        )
        p = checked(creation)
        assert p["status"] == "pending_review", p["blocking_error"]
        approval = review(reviewer, p)
        approved.append(checked(approval))
        requests.extend([creation, approval])
    merged = verify(reviewer, *approved)
    receipt = checked(merged)
    assert set(receipt["proposal_ids"]) == {p["proposal_id"] for p in approved}
    commit = s8_repos.host.resolve_commit(GENERIC, "refs/tags/" + receipt["candidate_tag"])
    assert commit == receipt["candidate_commit"]
    files = s8_repos.host.read_tree(GENERIC, commit)
    assert files["bundle/scripts/check-entry"].content == combined.encode()
    listed = reviewer.get(WB + "/s8b/receipts")
    assert (
        by_id(listed, "receipt_id", receipt["receipt_id"])["candidate_tag"]
        == receipt["candidate_tag"]
    )
    snapshot(
        "optional-log-" + ("merged" if split_changes else "single"),
        *requests,
        merged,
        listed,
        shell_runs=runs,
    )


@pytest.mark.parametrize(
    "body",
    [
        'test "$entry" = mr_pipeline\necho common',
        'true && [ "$entry" = mr_pipeline ]\necho common',
        LOG,
        LOG + "\nexit $?",
    ],
    ids=["standalone", "right-hand-test", "last-and-list", "propagated-status"],
)
def test_errexit_still_rejects_required_mr_tests(tmp_path, body):
    skill = tmp_path / s8_checks.SKILL
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("入口")
    path = skill / "check-entry"
    path.write_text("#!/bin/sh\nset -e\nentry=$1\n" + body + "\n")
    run = subprocess.run(["/bin/sh", str(path), "local_compile"], capture_output=True, timeout=5)
    assert run.returncode != 0
    with pytest.raises(ValueError, match="MR-only"):
        s8_checks.check_generic(tmp_path, tmp_path)
