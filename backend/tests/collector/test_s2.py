import pytest

from bwd.domains.collector._internal.signals import objective_tags
from bwd.kernel.models.collector import HealingRound, RoundClassification


def round_fact(k=1, outcome="local_verified", outer="success", exit_reason="completed", cases=()):
    return HealingRound(
        round_no=k,
        agent_report_outcome=outcome,
        outer_verify_status=outer,
        scheduler_exit_reason=exit_reason,
        case_access_records=list(cases),
    )


def route(disposition, banned=False, k=1):
    return RoundClassification(round_no=k, selected_disposition=disposition, policy_banned=banned)


@pytest.mark.parametrize(
    "outcome,disposition,banned,cases,expected",
    [
        ("repair_advised", "standard_flow", False, [], "STD_FLOW_TO_ADVISED"),
        (
            "repair_advised",
            "case_lookup_only",
            False,
            [{"page_id": "wiki-1"}],
            "POLICY_EXPECTED_HANDOFF",
        ),
        ("repair_advised", "diagnose_then_handoff", False, [], "POLICY_EXPECTED_HANDOFF"),
        ("unresolved", "standard_flow", True, [], "POLICY_EXPECTED_HANDOFF"),
        ("unresolved", "case_lookup_only", False, [], "POLICY_EXPECTED_HANDOFF"),
        ("unresolved", "standard_flow", False, [], "UNRESOLVED"),
        ("unresolved", "case_lookup_only", False, [{"page_id": "wiki-1"}], "UNRESOLVED"),
    ],
)
def test_skip_handoff_uses_classification_and_case_evidence(
    outcome, disposition, banned, cases, expected
):
    routes = [route(disposition, banned)]
    for final, outer in (("skip", "skip"), ("not_applicable", None)):
        rounds = [round_fact(outcome=outcome, outer=outer, cases=cases)]
        assert objective_tags(final, "not_applicable_skip", rounds, routes) == [expected]
    for final in ("success", "failed", "no_receipt"):
        rounds = [round_fact(outcome=outcome, outer=final, cases=cases)]
        assert expected not in objective_tags(final, "not_applicable_skip", rounds, routes)


def test_local_handoff_recovers_archived_route_only_for_eligible_status(collector, engine, storage):
    from sqlalchemy import delete
    from sqlalchemy.orm import Session

    from bwd.domains.collector._internal.signals import refresh_archived_tags
    from bwd.kernel.models.collector import HealingTask, SyncCursor

    collector.sync_ba()
    with Session(engine) as db, db.begin():
        task = db.get_one(HealingTask, "demo-gamma")
        task.entry_scenario = "local_compile"
        task.repo_id = task.mr_iid = task.mr_ref = None
        last = db.get_one(HealingRound, (task.healing_task_id, 1))
        last.outer_verify_status = None
        db.execute(delete(RoundClassification).filter_by(healing_task_id=task.healing_task_id))
        task.signal_tags = ["FAKE_FIX_RULE_TRIGGERED"]
        task.outer_final_status = "not_applicable"
        db.add(SyncCursor(job_name="collector.s2_archive_v1", cursor="complete"))
    assert collector.sync_ba() == 0
    with Session(engine) as db:
        task = db.get_one(HealingTask, "demo-gamma")
        assert task.signal_tags == ["FAKE_FIX_RULE_TRIGGERED", "POLICY_EXPECTED_HANDOFF"]
        storage.reads.clear()
        for final in ("success", "failed", "no_receipt"):
            task.outer_final_status = final
            refresh_archived_tags(db, task, storage)
            assert {"STD_FLOW_TO_ADVISED", "UNRESOLVED", "POLICY_EXPECTED_HANDOFF"}.isdisjoint(
                task.signal_tags
            )
        assert not storage.reads


def test_round_facts_survive_later_rounds_without_assigning_timeout_credit():
    rounds = [
        round_fact(1, outer="failed", exit_reason="timeout_30m"),
        round_fact(2, outer="failed"),
        round_fact(3),
    ]
    assert set(objective_tags("success", "extracted", rounds, [])) == {
        "LOCAL_PASS_OUTER_FAIL@round1",
        "LOCAL_PASS_OUTER_FAIL@round2",
        "MULTI_ROUND_SUCCESS",
    }
    assert "TIMEOUT_FAIL" in objective_tags("failed", "extracted", rounds[:2], [])


def test_known_rule_hit_excludes_clean_baseline():
    assert objective_tags("success", "extracted", [round_fact()], []) == ["SINGLE_ROUND_CLEAN_PASS"]
    assert objective_tags("success", "extracted", [round_fact()], [], rule_hit=True) == [
        "FAKE_FIX_RULE_TRIGGERED"
    ]


@pytest.mark.parametrize(
    "clicked,core,repo,state,extracted,advised,reverted,complete,expected",
    [
        (True, "+new", "one", "merged", True, False, False, True, "ACCEPTED_CLICK"),
        (False, "+new", "one", "merged", True, False, False, True, "SUSPECTED_MANUAL_ADOPT"),
        (False, "+other", "one", "merged", True, False, False, True, "SUSPECTED_HUMAN_MODIFIED"),
        (True, "+other", "one", "merged", True, False, False, True, "SUSPECTED_HUMAN_MODIFIED"),
        (False, "+new", "two", "merged", True, False, False, True, "SUSPECTED_REPLACED"),
        (True, "+new", "one", "closed", True, False, False, True, "NO_FOLLOWUP"),
        (True, "+new", "one", "merged", False, False, False, True, "N/A"),
        (True, "+new", "one", "merged", True, True, False, True, "N/A"),
        (True, "+new", "one", "merged", True, False, True, True, "N/A"),
        (False, "+new", "two", "merged", True, False, False, False, "N/A"),
    ],
)
def test_confidence_requires_material_repo_scoped_evidence(
    clicked, core, repo, state, extracted, advised, reverted, complete, expected
):
    from bwd.domains.collector._internal.adoption import classify_adoption, edits_by_file

    patch = (
        "diff --git a/pom.xml b/pom.xml\n--- a/pom.xml\n+++ b/pom.xml\n@@ -2 +2 @@\n-old\n+new\n"
    )
    candidate = edits_by_file(patch, [], "one")
    human = edits_by_file(
        patch.replace("+new", core).replace("@@ -2 +2 @@", "@@ -1,2 +89,2 @@\n context"), [], repo
    )
    result = classify_adoption(
        extracted=extracted,
        advised=advised,
        state=state,
        clicked=clicked,
        reverted=reverted,
        complete=complete,
        candidate=candidate,
        human=human,
    )
    assert result.label == expected


def test_same_pom_edit_in_another_profile_is_human_modified():
    from bwd.domains.collector._internal.adoption import classify_adoption, edits_by_file

    patch = "--- a/pom.xml\n+++ b/pom.xml\n@@ -5 +5 @@ ci\n-<jdk>11</jdk>\n+<jdk>17</jdk>\n"
    candidate = edits_by_file(patch, [], "repo")
    human = edits_by_file(patch.replace("-5 +5 @@ ci", "-23 +23 @@ release"), [], "repo")
    for clicked in (False, True):
        result = classify_adoption(
            extracted=True,
            advised=False,
            state="merged",
            clicked=clicked,
            reverted=False,
            complete=True,
            candidate=candidate,
            human=human,
        )
        assert result.label == "SUSPECTED_HUMAN_MODIFIED"
        assert result.similarity == 0.0


def test_plain_unified_patch_attributes_edits_to_each_file_and_keeps_header_like_source():
    from bwd.domains.collector._internal.adoption import edits_by_file
    from bwd.kernel.dtos import RepoFileRef

    diff = (
        "--- a/one.txt\n+++ b/one.txt\n@@ -1 +1 @@\n--- old content\n+++ new content\n"
        "--- a/two.txt\n+++ /dev/null\n@@ -1 +0,0 @@\n-last line\n"
    )
    assert edits_by_file(diff, [], "repo") == {
        RepoFileRef(repo_id="repo", path="one.txt"): (
            (1, "--- old content"),
            (2, "+++ new content"),
        ),
        RepoFileRef(repo_id="repo", path="two.txt"): ((1, "-last line"),),
    }


def test_multi_repo_patch_without_manifest_needs_a_repo_qualified_path():
    from bwd.domains.collector._internal.adoption import edits_by_file
    from bwd.kernel.dtos import RepoFileRef

    patch = "diff --git a/pom.xml b/pom.xml\n@@ -1 +1 @@\n-old\n+new\n"
    assert edits_by_file(patch, [], "one", ["one", "two"]) == {}
    qualified = patch.replace("pom.xml", "two/pom.xml")
    assert edits_by_file(qualified, [], "one", ["one", "two"]) == {
        RepoFileRef(repo_id="two", path="pom.xml"): ((1, "-old"), (2, "+new"))
    }
