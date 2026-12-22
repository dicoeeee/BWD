from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Connection, Engine
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

VALID = Path(__file__).with_name("valid_rows.sql").read_text()


@pytest.fixture
def conn(migrated: Engine) -> Iterator[Connection]:
    with migrated.connect() as connection:
        connection.exec_driver_sql(VALID)
        # The shared seed also runs against revision 0001, before evidence reviews existed.
        connection.exec_driver_sql("""
            INSERT INTO pattern_evidence_reviews
                (card_id,revision,pattern_id,source_version,verdict,note,reviewed_by,archive)
            VALUES ('card',1,'old','archived-v1','supports','checked round 1','reviewer',
                    '{"scope":"project:alpha/core","judgement":"mirror","round":{"round_no":1,
                    "invocation_id":"H/1","sections":{},"artifacts":{},"outer_status":null,
                    "outer_run":null}}')
        """)
        connection.exec_driver_sql("""
            INSERT INTO workbench_discussions VALUES ('D','ci-self-healing','pattern','old');
            INSERT INTO workbench_discussion_turns
                (turn_id,discussion_id,ordinal,client_id,actor,kind,state,text,week_key,
                 evidence_version,request_digest,context)
            VALUES ('T','D',1,'action','reviewer','question','queued','check','2026-W48',
                    'v','d','{}')
        """)
        connection.exec_driver_sql("""
            INSERT INTO workbench_proposal_revisions
              (proposal_id,revision,turn_id,diff,diff_sha256,target_repo,base_version,target_files,initial_status,guard)
            VALUES ('a',1,'T','diff','v','repo','base',ARRAY['path'],'draft','{}')
        """)
        yield connection


def rejected(conn: Connection, query: str, state: str, name: str) -> None:
    with pytest.raises(IntegrityError) as err:
        conn.exec_driver_sql(query)
    assert err.value.orig.sqlstate == state
    assert err.value.orig.diag.constraint_name == name


# Mutate valid rows one constraint at a time. Check the actual PostgreSQL
# constraint name, so an incidental FK/NOT NULL error cannot pass a test.
FIELDS = {
    "healing_rounds": "round_no",
    "round_attempts": "attempt_idx",
    "mr_backfill_events": "mr_state",
    "kb_blobs": "node_type status",
    "kb_blob_edges": "dst_node_type edge_type",
    "kb_snapshots": "snapshot_type build_status",
    "kb_snapshot_blobs": "node_type status",
    "kb_vocab_snapshots": "node_type",
    "kb_usage_logs": "case_source_id action",
    "kb_wiki_migration_batches": "status",
    "kb_wiki_migrations": "review_status",
    "legacy_eval.eval_samples": "difficulty expected_disposition status",
    "legacy_eval.eval_runs": "arm repeat_idx attempt_seq execution_status "
    "eval_verdict failure_class",
    "eval_batch_manifests": "optimization_goal p95_estimation_basis gate_status",
    "eval_fake_fix_findings": "source_type rule_code state",
    "problem_patterns": "status",
    "attribution_cards": "confidence",
    "pattern_evidence_reviews": "revision verdict",
    "workbench_discussions": "subject_kind",
    "workbench_discussion_turns": "ordinal kind state",
    "workbench_proposal_revisions": "revision",
    "improvement_proposals": "risk_level status",
    "s8_check_receipts": "stage",
    "releases": "release_kind status pending_operation manual_decision_action",
}
CHECKS = {
    "chk_skill_entries": "skills SET supported_entry_scenarios=ARRAY['mr_pipeline','mr_pipeline']",
    "chk_skill_eval_paths": "skills SET sealed_evidence_path=NULL",
    "chk_skill_enterprise_ref": "skills SET enterprise_repo_id=NULL",
    "chk_skill_status": "skills SET status='deleted'",
    "chk_skill_access_scope": "skills SET access_scope='global'",
    "chk_binding_scope": "skill_bindings SET project_id='unexpected'",
    "chk_binding_status": "skill_bindings SET status='archived'",
    "chk_binding_entry": "skill_bindings SET entry_scenario='invalid'",
    "chk_skill_resolution": "healing_tasks SET skill_resolution_source='current'",
    "chk_sample_tier": "legacy_eval.eval_samples SET sample_tier='project',project_id=''",
    "chk_sample_grade": "legacy_eval.eval_samples SET sample_grade='p0_must_pass'",
    "chk_release_skill": "releases SET skill_id=NULL WHERE release_kind='standard'",
    "chk_bwd_snapshot_not_wiki": "healing_tasks SET bwd_snapshot_id='wiki'",
    "chk_unqueried_or_wiki_has_no_bwd_snapshot": (
        "healing_tasks SET case_source_type='unqueried', bwd_snapshot_id='snap'"
    ),
    "chk_diff_uri_matches_extract_status": "healing_tasks SET diff_extract_status='extracted'",
    "chk_active_snapshot_must_be_ready": (
        "kb_snapshots SET build_status='failed' WHERE is_active_release"
    ),
    "chk_kb_usage_snapshot_required_for_bwd": "kb_usage_logs SET case_source_id='bwd-kb'",
    "chk_eval_run_batch_or_legacy": "legacy_eval.eval_runs SET arm=NULL WHERE run_uuid='run2'",
}
for table, fields in FIELDS.items():
    for column in fields.split():
        value = "'invalid'"
        if column in ("round_no", "attempt_idx", "attempt_seq", "repeat_idx", "revision"):
            value = "0"
        elif (table, column) == ("releases", "status"):
            value = "'pending_manual_confirm'"
        suffix = {
            "kb_usage_logs": ", snapshot_id='snap'",
            "kb_snapshots": " WHERE snapshot_id='parent'",
        }.get(table, "")
        CHECKS[f"{table.split('.')[-1]}_{column}_check"] = f"{table} SET {column}={value}{suffix}"

CHECKS["workbench_discussion_turns_ordinal_check"] = "workbench_discussion_turns SET ordinal=0"

RESTRICT = {
    "workbench_proposal_revisions_turn_id_fkey": "workbench_discussion_turns WHERE turn_id='T'",
    "kb_snapshots_parent_snapshot_id_fkey": "kb_snapshots WHERE snapshot_id='parent'",
    "kb_snapshot_blobs_blob_sha_indexer_version_fkey": "kb_blobs",
    "kb_wiki_migrations_batch_id_fkey": "kb_wiki_migration_batches",
    "eval_sample_versions_sample_id_fkey": "legacy_eval.eval_samples",
    "eval_runs_sample_id_sample_version_fkey": "legacy_eval.eval_sample_versions",
    "eval_runs_retry_of_uuid_fkey": "legacy_eval.eval_runs WHERE run_uuid='run1'",
    "problem_patterns_merged_into_pattern_id_fkey": "problem_patterns WHERE pattern_id='P'",
    "pattern_evidence_reviews_pattern_id_fkey": "problem_patterns WHERE pattern_id='old'",
    "releases_batch_run_id_fkey": "eval_batch_manifests",
    "releases_target_snapshot_id_fkey": "kb_snapshots WHERE snapshot_id='target'",
    "releases_rolled_back_to_release_id_fkey": "releases WHERE release_id='old'",
    "release_audit_events_release_id_fkey": "releases WHERE release_id='open'",
}
SKILL_CHILDREN = (
    "workbench_discussions",
    "skill_bindings",
    "healing_tasks",
    "problem_patterns",
    "improvement_proposals",
    "s8_check_receipts",
    "eval_batch_manifests",
    "releases",
)
for table in SKILL_CHILDREN:
    RESTRICT[f"{table}_skill_id_fkey"] = "skills WHERE skill_id='isolated'"

PARTIAL = {
    "idx_skill_bindings_unique_active": (
        "skill_bindings SET entry_scenario='mr_pipeline' WHERE entry_scenario='local_compile'"
    ),
    "idx_kb_snapshots_single_active": "kb_snapshots SET is_active_release=true",
    "idx_eval_runs_single_effective": (
        "legacy_eval.eval_runs SET is_effective_attempt=true WHERE run_uuid='run1'"
    ),
    "idx_eval_runs_attempt_seq": "legacy_eval.eval_runs SET attempt_seq=2 WHERE run_uuid='run1'",
    "idx_proposals_unique_active_week": "improvement_proposals SET status='approved'",
    "idx_releases_single_open": "releases SET status='pending' WHERE release_id='old'",
}


def test_negative_cases_cover_entire_catalog(conn: Connection) -> None:
    constraints = dict(
        conn.exec_driver_sql("""
        SELECT conname, contype FROM pg_constraint
        WHERE connamespace IN ('public'::regnamespace, 'legacy_eval'::regnamespace)
          AND (contype='c' OR (contype='f' AND confdeltype='r'))
    """).all()
    )
    assert CHECKS.keys() == {k for k, v in constraints.items() if v == "c"}
    assert RESTRICT.keys() == {k for k, v in constraints.items() if v == "f"}
    assert PARTIAL.keys() == set(
        conn.exec_driver_sql("""
        SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
        WHERE i.indisunique AND i.indpred IS NOT NULL
          AND c.relnamespace IN ('public'::regnamespace, 'legacy_eval'::regnamespace)
    """).scalars()
    )
    print(
        f"Negative cases: {len(CHECKS)} CHECK, {len(RESTRICT)} RESTRICT, "
        f"{len(PARTIAL)} partial unique indexes"
    )


@pytest.mark.parametrize("name", CHECKS)
def test_check_constraint(conn: Connection, name: str) -> None:
    rejected(conn, "UPDATE " + CHECKS[name], "23514", name)


@pytest.mark.parametrize("name", RESTRICT)
def test_delete_restrict(conn: Connection, name: str) -> None:
    if name.endswith("_skill_id_fkey"):
        conn.exec_driver_sql(
            "INSERT INTO skills "
            "(skill_id,display_name,platform_a_name,git_repo_id,skill_dir, "
            "supported_entry_scenarios) "
            "VALUES ('isolated','test','test','r','s',ARRAY['mr_pipeline'])"
        )
        table = name.removesuffix("_skill_id_fkey")
        conn.exec_driver_sql(f"UPDATE {table} SET skill_id='isolated'")
    rejected(conn, "DELETE FROM " + RESTRICT[name], "23503", name)


@pytest.mark.parametrize("name", PARTIAL)
def test_partial_unique(conn: Connection, name: str) -> None:
    rejected(conn, "UPDATE " + PARTIAL[name], "23505", name)


@pytest.mark.parametrize(
    "change, name",
    [
        ("bwd_snapshot_id='WiKi'", "chk_bwd_snapshot_not_wiki"),
        (
            "case_source_type='corp_wiki', bwd_snapshot_id='s'",
            "chk_unqueried_or_wiki_has_no_bwd_snapshot",
        ),
        ("candidate_diff_uri='s3://diff'", "chk_diff_uri_matches_extract_status"),
    ],
)
def test_healing_cross_field_variants(conn: Connection, change: str, name: str) -> None:
    rejected(conn, f"UPDATE healing_tasks SET {change}", "23514", name)


def test_legacy_eval_and_no_diff_evidence(conn: Connection) -> None:
    assert conn.exec_driver_sql("""
        SELECT batch_run_id, legacy_eval_id, arm, repeat_idx
        FROM legacy_eval.eval_runs WHERE run_uuid='legacy'
    """).one() == (None, "1", None, None)
    assert conn.exec_driver_sql("""
        SELECT candidate_diff_sha256, evidence_digest FROM eval_fake_fix_findings
    """).one() == (None, "receipt")
    with pytest.raises(IntegrityError) as err:
        conn.exec_driver_sql("UPDATE eval_fake_fix_findings SET evidence_digest=NULL")
    assert err.value.orig.sqlstate == "23502"


def test_vector_orm_round_trip_and_reject_wrong_dimension(conn: Connection) -> None:
    from bwd.kernel.models import KbBlob

    with Session(conn) as session:
        blob = session.get(KbBlob, ("blob", "1"))
        blob.summary_embedding = [1.0] + [0.0] * 511
        session.flush()
        session.refresh(blob)
        assert list(blob.summary_embedding) == [1.0] + [0.0] * 511
        with pytest.raises(DataError, match="expected 512 dimensions"):
            conn.exec_driver_sql("UPDATE kb_blobs SET summary_embedding='[1,2]'")
