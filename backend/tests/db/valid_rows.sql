-- A minimal linked graph. Each test mutates it inside a rolled-back transaction.
INSERT INTO healing_tasks (
    healing_task_id, product_id, project_id, lineage_id, entry_scenario, log_source,
    skill_runtime_context, skill_version, case_source_type, outer_final_status,
    diff_extract_status, task_started_at
) VALUES ('H','alpha','core','lin_unk_H','mr_pipeline','BA','inline_ci_job',
          '1','bwd_kb','failed','failed_missing',now());
INSERT INTO healing_rounds (healing_task_id,round_no,invocation_id,scheduler_exit_reason)
VALUES ('H',1,'I','completed');
INSERT INTO round_attempts (invocation_id,attempt_idx) VALUES ('I',1);
INSERT INTO mr_backfill_events (healing_task_id,repo_id,mr_iid,mr_ref) VALUES ('H','r','1','r!1');

INSERT INTO kb_snapshots (snapshot_id,repo_commits_digest,repo_commits,shared_commit_sha,
                          snapshot_type,parent_snapshot_id,build_status,is_active_release)
VALUES ('parent','1','{}','abc','archived',NULL,'ready',false),
       ('target','2','{}','abc','released','parent','ready',true);
INSERT INTO kb_blobs (blob_sha,indexer_version,node_type,status,ai_access,access_scope)
VALUES ('blob','1','case','published',true,'internal-public');
INSERT INTO kb_blob_edges (blob_sha,indexer_version,edge_seq,src_ref,dst_ref,dst_node_type,edge_type)
VALUES ('blob','1',1,'C','pat:P','problem_pattern','INSTANCE_OF');
INSERT INTO kb_snapshot_blobs (snapshot_id,repo_id,file_path,node_id,blob_sha,indexer_version,
                               node_type,status,ai_access,access_scope)
VALUES ('target','repo','C.md','C','blob','1','case','published',true,'internal-public');
INSERT INTO kb_vocab_snapshots (shared_commit_sha,node_id,node_type,name)
VALUES ('abc','jdk','tech_entity','JDK');
INSERT INTO kb_usage_logs (case_source_id,product_id,action,latency_ms)
VALUES ('corp-wiki','alpha','wiki_search',1);
INSERT INTO kb_wiki_migration_batches (batch_id,product_id) VALUES ('B','alpha');
INSERT INTO kb_wiki_migrations (migration_id,product_id,batch_id,wiki_page_id,source_url,
                                source_content_sha256,target_repo_id,target_node_id,
                                target_file_path,draft_markdown)
VALUES ('M','alpha','B','1','wiki:1','sha','r','C','C.md','text');

INSERT INTO legacy_eval.eval_samples (sample_id,lineage_id,product_id,language,build_tool,
    eval_category_code,difficulty,entry_scenario,skill_runtime_context,
    expected_disposition,expected_route)
VALUES ('S','lin_unk_H','alpha','java','maven','dep','easy','mr_pipeline','inline_ci_job',
        'must_fix','standard_flow');
INSERT INTO legacy_eval.eval_sample_versions (sample_id,sample_version,problem_input_uri,
                                              scoring_spec_json,tags_snapshot,content_sha256)
VALUES ('S',1,'s3://input','{}','{}','sha');
INSERT INTO legacy_eval.eval_runs (run_uuid,sample_id,sample_version,idempotency_key,
    request_payload_sha256,execution_status,legacy_eval_id)
VALUES ('legacy','S',1,'legacy:1:test','sha','queued','1');
INSERT INTO legacy_eval.eval_runs (run_uuid,sample_id,sample_version,idempotency_key,
    request_payload_sha256,execution_status,batch_run_id,arm,repeat_idx,
    attempt_seq,retry_of_uuid,is_effective_attempt)
VALUES ('run1','S',1,'k1','sha','infra_failed','batch','candidate',1,1,NULL,false),
       ('run2','S',1,'k2','sha','queued','batch','candidate',1,2,'run1',true);
INSERT INTO eval_batch_manifests (batch_run_id,dataset_version,dataset_manifest_sha256,
    optimization_goal,baseline_skill_ref,candidate_skill_ref,gate_rule_version,
    tag_query_rules,frozen_samples,paired_runs,total_executions,estimated_container_hours,
    available_concurrency,estimated_p95_minutes)
VALUES ('batch','ds1','sha','efficiency','{}','{}','1','[]','[]',1,2,0.5,1,30);
INSERT INTO eval_fake_fix_findings (finding_id,source_type,source_ref_id,rule_version,
    rule_code,evidence_digest,evidence_excerpt)
VALUES ('finding','eval_run','run2','1','MANIFEST_OR_ZERO_MOD_VIOLATION','receipt','new commit');

INSERT INTO problem_patterns (pattern_id,primary_category,title,representative_fingerprint,
                              attribution_type,improvement_layer,merged_into_pattern_id)
VALUES ('P','dep','Mirror','blocked mirror','knowledge_gap','bwd_knowledge',NULL),
       ('old','dep','Archive','blocked mirror','knowledge_gap','bwd_knowledge','P');
INSERT INTO attribution_cards (card_id,healing_task_id,primary_category,disposition_verdict,
    attribution_type,root_cause,improvement_target,error_fingerprint,confidence)
VALUES ('card','H','dep','repair_failed','knowledge_gap','mirror','{}','blocked mirror','high');
INSERT INTO improvement_proposals (proposal_id,pattern_id,week_key,title,improvement_layer,
                                   risk_level,git_diff_text,status)
VALUES ('a','P','2026-W49','fix','generic_skill','low','diff','draft'),
       ('b','P','2026-W49','fix','generic_skill','low','diff','rejected');
INSERT INTO s8_check_receipts (receipt_id,stage,proposal_or_bundle_id,verified_baseline_json,
                               generic_skill_sha256,catalog_exit_code,check_summary_json)
VALUES ('R','s8a','a','{}','sha',0,'{}');
INSERT INTO releases (release_id,target_snapshot_id,created_by,status,batch_run_id,
                      rolled_back_to_release_id,release_kind,skill_id)
VALUES ('old','target','user','completed','batch',NULL,'standard','ci-self-healing'),
       ('open','target','user','PENDING_MANUAL_CONFIRM',NULL,'old','rollback','ci-self-healing');
INSERT INTO release_audit_events (release_id,event_type) VALUES ('open','lock_acquired');
