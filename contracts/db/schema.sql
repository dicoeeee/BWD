-- ============================================================================
-- BWD Phase 1 Canonical PostgreSQL 16 + pgvector Schema (30 Tables)
-- Source of Truth: contracts/db/schema.sql
-- Locked Embedding Dimension: vector(512) -> BAAI/bge-small-zh-v1.5 (+ 512d stub)
-- Ownership Split:
--   * BWD Owned (`public` schema): 29 tables
--   * Existing Eval Service Owned (`legacy_eval` schema in Dev Mock; separate DB
--     in Enterprise Stage 1-2a; merged into BWD in Stage 2b): 4 tables
--     (ZERO cross-boundary foreign keys between `public` and `legacy_eval`!)
-- Note: In enterprise PG, vector & pg_trgm extensions may be pre-installed by DBA.
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE SCHEMA IF NOT EXISTS legacy_eval;

-- ============================================================================
-- 0. SKILL REGISTRY AND SHARED SYNC STATE (3 Tables · BWD `public`)
-- ============================================================================

CREATE TABLE skills (
    skill_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    platform_a_name TEXT NOT NULL UNIQUE,
    git_repo_id TEXT NOT NULL,
    skill_dir TEXT NOT NULL,
    verified_ref TEXT NOT NULL DEFAULT 'refs/bwd/seed',
    eval_dir TEXT,
    sealed_evidence_path TEXT,
    verified_eval_ref TEXT,
    enterprise_repo_id TEXT,
    verified_enterprise_ref TEXT,
    allowed_skips TEXT[] NOT NULL DEFAULT '{}',
    runtime_config_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    supported_entry_scenarios TEXT[] NOT NULL,
    applicable_languages TEXT[] NOT NULL DEFAULT '{}',
    applicable_build_tools TEXT[] NOT NULL DEFAULT '{}',
    access_scope TEXT NOT NULL DEFAULT 'internal-public',
    status TEXT NOT NULL DEFAULT 'active',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_skill_entries CHECK (cardinality(supported_entry_scenarios) BETWEEN 1 AND 4 AND array_ndims(supported_entry_scenarios) = 1 AND array_position(supported_entry_scenarios, NULL) IS NULL AND supported_entry_scenarios <@ ARRAY['mr_pipeline', 'local_compile', 'local_log_download', 'version_pipeline']::text[] AND cardinality(supported_entry_scenarios) = ('mr_pipeline' = ANY(supported_entry_scenarios))::int + ('local_compile' = ANY(supported_entry_scenarios))::int + ('local_log_download' = ANY(supported_entry_scenarios))::int + ('version_pipeline' = ANY(supported_entry_scenarios))::int),
    CONSTRAINT chk_skill_eval_paths CHECK ((eval_dir IS NULL) = (sealed_evidence_path IS NULL) AND (verified_eval_ref IS NULL OR eval_dir IS NOT NULL)),
    CONSTRAINT chk_skill_enterprise_ref CHECK (enterprise_repo_id IS NOT NULL OR verified_enterprise_ref IS NULL),
    CONSTRAINT chk_skill_access_scope CHECK (access_scope ~ '^(internal-public|product:[[:alnum:]_-][[:alnum:]_.-]*|project:[[:alnum:]_-][[:alnum:]_.-]*/[[:alnum:]_-][[:alnum:]_.-]*)$'),
    CONSTRAINT chk_skill_status CHECK (status IN ('active','archived'))
);

CREATE TABLE skill_bindings (
    binding_id TEXT PRIMARY KEY,
    skill_id TEXT NOT NULL REFERENCES skills(skill_id) ON DELETE RESTRICT,
    entry_scenario TEXT NOT NULL,
    scope_level TEXT NOT NULL,
    product_id TEXT,
    project_id TEXT,
    repo_id TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_binding_entry CHECK (entry_scenario IN ('mr_pipeline', 'local_compile', 'local_log_download', 'version_pipeline')),
    CONSTRAINT chk_binding_status CHECK (status IN ('active','inactive')),
    CONSTRAINT chk_binding_scope CHECK ((scope_level = 'global' AND product_id IS NULL AND project_id IS NULL AND repo_id IS NULL) OR (scope_level = 'product' AND product_id IS NOT NULL AND product_id <> '' AND project_id IS NULL AND repo_id IS NULL) OR (scope_level = 'project' AND product_id IS NOT NULL AND product_id <> '' AND project_id IS NOT NULL AND project_id <> '' AND repo_id IS NULL) OR (scope_level = 'repo' AND product_id IS NOT NULL AND product_id <> '' AND project_id IS NOT NULL AND project_id <> '' AND repo_id IS NOT NULL AND repo_id <> ''))
);

CREATE UNIQUE INDEX idx_skill_bindings_unique_active ON skill_bindings
    (entry_scenario, scope_level, product_id, project_id, repo_id) NULLS NOT DISTINCT
    WHERE status = 'active';

CREATE TABLE sync_cursors (
    job_name                TEXT PRIMARY KEY, -- e.g. 'collector.sync_ba', 'collector.sync_mr_backfill'
    cursor                  TEXT,
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ============================================================================
-- 1. COLLECTOR DOMAIN (5 Tables · BWD `public`)
-- ============================================================================

CREATE TABLE healing_tasks (
    healing_task_id         TEXT PRIMARY KEY,
    product_id              TEXT NOT NULL,
    project_id              TEXT NOT NULL,
    lineage_id              TEXT NOT NULL, -- canonical lin_<sha256[:12]> or lin_unk_<task_id>
    entry_scenario          TEXT NOT NULL, -- mr_pipeline | local_compile | local_log_download | version_pipeline
    log_source              TEXT NOT NULL,
    skill_runtime_context   TEXT NOT NULL, -- inline_ci_job | local_checkout | terminal_repair
    repo_id                 TEXT,          -- canonical primary repo identifier (paired with mr_iid)
    mr_iid                  TEXT,          -- repo-scoped MR identifier
    mr_ref                  TEXT,          -- canonical "<repo_id>!<mr_iid>" display ref
    repo_baselines          JSONB NOT NULL DEFAULT '[]'::jsonb, -- [{repo_id, repo_url, baseline_sha}]
    skill_version           TEXT NOT NULL,
    release_id              TEXT,          -- nullable for pre-BWD Wiki-era tasks; populated even if bwd_snapshot_id IS NULL
    case_source_type        TEXT NOT NULL, -- corp_wiki | bwd_kb | dual | unqueried
    bwd_snapshot_id         TEXT,          -- nullable; MUST be NULL when BWD was not queried (never "wiki")
    outer_final_status      TEXT NOT NULL, -- success | failed | skip | no_receipt | not_applicable
    diff_extract_status     TEXT NOT NULL, -- extracted | not_applicable_skip | failed_missing
    candidate_diff_uri      TEXT,
    repro_env_meta          JSONB,         -- {container_image_ref, repro_build_cmd, expected_failure_fingerprint, preexisting_dirty_files[]}
    ba_source_id            TEXT,          -- external BA record identifier
    ba_updated_at           TIMESTAMPTZ,   -- external BA record updated_at for stable keyset pagination
    signal_tags             TEXT[] NOT NULL DEFAULT '{}',
    post_adoption_label     TEXT NOT NULL DEFAULT 'N/A',
    task_started_at         TIMESTAMPTZ NOT NULL,
    task_finished_at        TIMESTAMPTZ,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_bwd_snapshot_not_wiki
        CHECK (bwd_snapshot_id IS NULL OR lower(bwd_snapshot_id) <> 'wiki'),
    CONSTRAINT chk_unqueried_or_wiki_has_no_bwd_snapshot
        CHECK (case_source_type NOT IN ('corp_wiki', 'unqueried') OR bwd_snapshot_id IS NULL),
    CONSTRAINT chk_diff_uri_matches_extract_status
        CHECK (
            (diff_extract_status = 'extracted' AND candidate_diff_uri IS NOT NULL)
            OR (diff_extract_status IN ('not_applicable_skip', 'failed_missing') AND candidate_diff_uri IS NULL)
        ),
    skill_id TEXT NOT NULL DEFAULT 'ci-self-healing' REFERENCES skills(skill_id) ON DELETE RESTRICT,
    skill_resolution_source TEXT NOT NULL DEFAULT 'legacy_default',
    binding_snapshot_ref TEXT,
    CONSTRAINT chk_skill_resolution CHECK (skill_resolution_source IN ('ba_explicit','binding_resolved','legacy_default'))
);
CREATE INDEX idx_healing_tasks_skill_id ON healing_tasks (skill_id);

CREATE INDEX idx_healing_tasks_release ON healing_tasks (release_id, task_started_at);
CREATE INDEX idx_healing_tasks_product ON healing_tasks (product_id, task_started_at DESC);
CREATE INDEX idx_healing_tasks_lineage ON healing_tasks (lineage_id);
CREATE INDEX idx_healing_tasks_signals_gin ON healing_tasks USING GIN (signal_tags);

CREATE TABLE healing_rounds (
    healing_task_id             TEXT NOT NULL REFERENCES healing_tasks (healing_task_id) ON DELETE CASCADE,
    round_no                    INTEGER NOT NULL CHECK (round_no >= 1),
    invocation_id               TEXT NOT NULL UNIQUE,
    scheduler_exit_reason       TEXT NOT NULL, -- completed | timeout_30m | infra_error
    agent_report_outcome        TEXT,          -- local_verified | repair_advised | unresolved | NULL
    report_missing              BOOLEAN NOT NULL DEFAULT FALSE,
    outer_verify_run_id         TEXT,
    outer_verify_status         TEXT,          -- success | failed | skip | NULL
    candidate_fingerprint       TEXT,
    artifacts_uris              JSONB NOT NULL DEFAULT '{}'::jsonb,
    parsed_report_sections      JSONB,
    prev_round_memory_summary   TEXT,
    case_access_records         JSONB NOT NULL DEFAULT '[]'::jsonb,
    duration_sec                INTEGER,
    token_usage                 JSONB,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (healing_task_id, round_no)
);

CREATE TABLE round_attempts (
    invocation_id           TEXT NOT NULL REFERENCES healing_rounds (invocation_id) ON DELETE CASCADE,
    attempt_idx             INTEGER NOT NULL CHECK (attempt_idx >= 1),
    candidate_fingerprint   TEXT,
    local_verify_result     TEXT,
    decision_control        TEXT,
    evidence_ref            TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (invocation_id, attempt_idx)
);

CREATE TABLE round_classifications (
    id                      BIGSERIAL PRIMARY KEY,
    healing_task_id         TEXT NOT NULL,
    round_no                INTEGER NOT NULL,
    failure_object_idx      INTEGER NOT NULL DEFAULT 1,
    profile_id              TEXT NOT NULL,
    profile_version         TEXT NOT NULL,
    initial_path            TEXT,
    final_path              TEXT NOT NULL,
    primary_category        TEXT NOT NULL,
    all_categories          TEXT[] NOT NULL DEFAULT '{}',
    selected_disposition    TEXT NOT NULL,
    policy_banned           BOOLEAN NOT NULL DEFAULT FALSE,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (healing_task_id, round_no) REFERENCES healing_rounds (healing_task_id, round_no) ON DELETE CASCADE,
    UNIQUE (healing_task_id, round_no, failure_object_idx)
);

CREATE INDEX idx_round_cls_primary_cat ON round_classifications (primary_category);

CREATE TABLE mr_backfill_events (
    healing_task_id             TEXT PRIMARY KEY REFERENCES healing_tasks (healing_task_id) ON DELETE CASCADE,
    repo_id                     TEXT NOT NULL,
    mr_iid                      TEXT NOT NULL,
    mr_ref                      TEXT NOT NULL, -- "<repo_id>!<mr_iid>"
    mr_state                    TEXT NOT NULL DEFAULT 'open' CHECK (mr_state IN ('open', 'merged', 'closed')),
    click_apply_event           BOOLEAN NOT NULL DEFAULT FALSE,
    click_apply_at              TIMESTAMPTZ,
    candidate_fingerprint       TEXT,
    failed_commit_sha           TEXT,
    green_commit_sha            TEXT,
    merged_commit_sha           TEXT,
    merged_at                   TIMESTAMPTZ,
    reverted_event              BOOLEAN NOT NULL DEFAULT FALSE,
    reverted_at                 TIMESTAMPTZ,
    repo_diff_ranges            JSONB NOT NULL DEFAULT '[]'::jsonb, -- [{repo_id, failed_sha, green_sha, source_head_sha, merged_sha, diff_base_sha, diff_head_sha, diff_uri}]
    human_net_diff_uri          TEXT,          -- combined human diff archive URI
    human_modified_files        JSONB NOT NULL DEFAULT '[]'::jsonb, -- [{repo_id, path}]
    candidate_modified_files    JSONB NOT NULL DEFAULT '[]'::jsonb, -- [{repo_id, path}]
    diff_similarity_score       DOUBLE PRECISION,
    last_synced_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ============================================================================
-- 2. KNOWLEDGE BASE DOMAIN (9 Tables · BWD `public`)
-- ============================================================================

CREATE TABLE kb_blobs (
    blob_sha                TEXT NOT NULL,
    indexer_version         TEXT NOT NULL,
    node_type               TEXT NOT NULL CHECK (node_type IN ('case', 'knowledge', 'pitfall', 'meta_cross_links')),
    subtype                 TEXT,
    title                   TEXT NOT NULL DEFAULT '',
    summary                 TEXT NOT NULL DEFAULT '',
    rendered_markdown       TEXT NOT NULL DEFAULT '',
    frontmatter_json        JSONB NOT NULL DEFAULT '{}'::jsonb,
    category_code           TEXT,
    scope_level             TEXT,
    scope_ref               TEXT,
    status                  TEXT NOT NULL CHECK (status IN ('draft', 'published', 'needs_review', 'deprecated')),
    ai_access               BOOLEAN NOT NULL,
    access_scope            TEXT NOT NULL, -- internal-public | product:<id> | project:<prod>/<proj> (CI forbids missing)
    source_lineage_id       TEXT,
    error_fingerprints      TEXT[] NOT NULL DEFAULT '{}',
    fingerprint_text        TEXT NOT NULL DEFAULT '',
    fts_tsv                 TSVECTOR,
    summary_embedding       vector(512),   -- BAAI/bge-small-zh-v1.5 (512d) + 512d CI stub
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (blob_sha, indexer_version)
);

CREATE INDEX idx_kb_blobs_fts ON kb_blobs USING GIN (fts_tsv);
CREATE INDEX idx_kb_blobs_fp_trgm ON kb_blobs USING GIN (fingerprint_text gin_trgm_ops);
CREATE INDEX idx_kb_blobs_err_fp_gin ON kb_blobs USING GIN (error_fingerprints);
CREATE INDEX idx_kb_blobs_vec ON kb_blobs USING hnsw (summary_embedding vector_cosine_ops);

CREATE TABLE kb_blob_edges (
    blob_sha                TEXT NOT NULL,
    indexer_version         TEXT NOT NULL,
    edge_seq                INTEGER NOT NULL,
    src_ref                 TEXT NOT NULL, -- relative node_id (resolved via declaring repo_id) or shared:<id>
    dst_ref                 TEXT NOT NULL, -- shared:<id>, pat:<id>, vocab:<id>, or local node_id
    dst_node_type           TEXT NOT NULL CHECK (dst_node_type IN ('case', 'knowledge', 'pitfall', 'problem_pattern', 'category', 'tech_entity', 'scope')),
    edge_type               TEXT NOT NULL CHECK (edge_type IN ('INSTANCE_OF', 'HAS_PITFALL', 'GUIDED_BY', 'INVOLVES_TECH', 'BELONGS_TO_CATEGORY', 'SCOPED_TO', 'CONFLICTS_WITH', 'SUPERSEDES')),
    properties              JSONB NOT NULL DEFAULT '{}'::jsonb,
    weight                  DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    PRIMARY KEY (blob_sha, indexer_version, edge_seq),
    FOREIGN KEY (blob_sha, indexer_version) REFERENCES kb_blobs (blob_sha, indexer_version) ON DELETE CASCADE
);

CREATE INDEX idx_kb_blob_edges_src ON kb_blob_edges (src_ref, edge_type);
CREATE INDEX idx_kb_blob_edges_dst ON kb_blob_edges (dst_ref, edge_type);

CREATE TABLE kb_snapshots (
    snapshot_id             TEXT PRIMARY KEY,
    repo_commits_digest     TEXT NOT NULL UNIQUE, -- sha256 of canonical sorted [(repo_id, commit_sha, indexer_version)]
    repo_commits            JSONB NOT NULL,
    shared_commit_sha       TEXT NOT NULL,
    snapshot_type           TEXT NOT NULL CHECK (snapshot_type IN ('candidate', 'released', 'archived')),
    parent_snapshot_id      TEXT REFERENCES kb_snapshots (snapshot_id) ON DELETE RESTRICT,
    linked_release_id       TEXT,
    build_status            TEXT NOT NULL DEFAULT 'building' CHECK (build_status IN ('building', 'ready', 'failed')),
    build_error             TEXT,
    is_active_release       BOOLEAN NOT NULL DEFAULT FALSE,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_active_snapshot_must_be_ready
        CHECK (NOT is_active_release OR build_status = 'ready')
);

CREATE UNIQUE INDEX idx_kb_snapshots_single_active ON kb_snapshots (is_active_release) WHERE is_active_release = TRUE;

CREATE TABLE kb_snapshot_blobs (
    snapshot_id             TEXT NOT NULL REFERENCES kb_snapshots (snapshot_id) ON DELETE CASCADE,
    repo_id                 TEXT NOT NULL,
    file_path               TEXT NOT NULL,
    node_id                 TEXT NOT NULL, -- 'META:cross_links' for relations/cross_links.yaml
    blob_sha                TEXT NOT NULL,
    indexer_version         TEXT NOT NULL,
    node_type               TEXT NOT NULL CHECK (node_type IN ('case', 'knowledge', 'pitfall', 'meta_cross_links')),
    status                  TEXT NOT NULL CHECK (status IN ('draft', 'published', 'needs_review', 'deprecated')),
    ai_access               BOOLEAN NOT NULL,
    access_scope            TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, repo_id, file_path),
    UNIQUE (snapshot_id, repo_id, node_id),
    FOREIGN KEY (blob_sha, indexer_version) REFERENCES kb_blobs (blob_sha, indexer_version) ON DELETE RESTRICT
);

CREATE INDEX idx_kb_snap_blobs_filter ON kb_snapshot_blobs (snapshot_id, repo_id, ai_access, status, access_scope);
CREATE INDEX idx_kb_snap_blobs_blob ON kb_snapshot_blobs (snapshot_id, blob_sha, indexer_version);

CREATE TABLE kb_vocab_snapshots (
    shared_commit_sha       TEXT NOT NULL,
    node_id                 TEXT NOT NULL,
    node_type               TEXT NOT NULL CHECK (node_type IN ('category', 'tech_entity', 'scope')),
    name                    TEXT NOT NULL,
    aliases                 TEXT[] NOT NULL DEFAULT '{}',
    parent_id               TEXT,
    meta                    JSONB NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (shared_commit_sha, node_id)
);

CREATE TABLE kb_usage_logs (
    log_id                  BIGSERIAL PRIMARY KEY,
    run_id                  TEXT,
    failure_object_key      TEXT NOT NULL DEFAULT 'default',
    case_source_id          TEXT NOT NULL DEFAULT 'bwd-kb' CHECK (case_source_id IN ('bwd-kb', 'corp-wiki')),
    budget_started_at       TIMESTAMPTZ,
    snapshot_id             TEXT, -- nullable ONLY when case_source_id = 'corp-wiki'
    product_id              TEXT NOT NULL,
    project_id              TEXT,
    action                  TEXT NOT NULL CHECK (action IN ('ls', 'grep', 'read', 'search', 'graph', 'wiki_search')),
    query_text              TEXT,
    filters                 JSONB NOT NULL DEFAULT '{}'::jsonb,
    seed_node_ids           TEXT[] NOT NULL DEFAULT '{}',
    expanded_node_ids       TEXT[] NOT NULL DEFAULT '{}',
    returned_case_ids       TEXT[] NOT NULL DEFAULT '{}', -- ONLY node_type='case'
    read_node_ids           TEXT[] NOT NULL DEFAULT '{}',
    counted_as_search       BOOLEAN NOT NULL DEFAULT FALSE,
    counted_as_doc_read     BOOLEAN NOT NULL DEFAULT FALSE,
    latency_ms              INTEGER NOT NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_kb_usage_snapshot_required_for_bwd
        CHECK (case_source_id = 'corp-wiki' OR snapshot_id IS NOT NULL)
);

CREATE INDEX idx_kb_usage_budget ON kb_usage_logs (run_id, failure_object_key, created_at);

CREATE TABLE kb_node_stats (
    repo_id                 TEXT NOT NULL,
    node_id                 TEXT NOT NULL,
    hit_30d                 INTEGER NOT NULL DEFAULT 0,
    read_30d                INTEGER NOT NULL DEFAULT 0,
    fail_after_read_30d     INTEGER NOT NULL DEFAULT 0,
    stale_alert             BOOLEAN NOT NULL DEFAULT FALSE,
    last_hit_at             TIMESTAMPTZ,
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (repo_id, node_id)
);

CREATE TABLE kb_wiki_migration_batches (
    batch_id                TEXT PRIMARY KEY,
    product_id              TEXT NOT NULL,
    total_pages             INTEGER NOT NULL DEFAULT 0,
    sample_size             INTEGER NOT NULL DEFAULT 0,
    sampled_checked         INTEGER NOT NULL DEFAULT 0,
    sampled_passed          INTEGER NOT NULL DEFAULT 0,
    reject_threshold        DOUBLE PRECISION NOT NULL DEFAULT 0.85,
    status                  TEXT NOT NULL DEFAULT 'importing' CHECK (status IN ('importing', 'pending_sampling', 'approved', 'rejected_below_threshold')),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE kb_wiki_migrations (
    migration_id            TEXT PRIMARY KEY,
    product_id              TEXT NOT NULL,
    batch_id                TEXT NOT NULL REFERENCES kb_wiki_migration_batches (batch_id) ON DELETE RESTRICT,
    wiki_page_id            TEXT NOT NULL,
    wiki_revision           TEXT,          -- nullable when source Wiki omits revision -> forced pending review
    source_url              TEXT NOT NULL,
    source_content_sha256   TEXT NOT NULL,
    source_content_uri      TEXT,          -- frozen imported source text in S3/MinIO for 3-column review
    source_anchor           TEXT,
    target_repo_id          TEXT NOT NULL,
    target_node_id          TEXT NOT NULL,
    target_file_path        TEXT NOT NULL,
    last_applied_commit     TEXT,
    last_applied_blob_sha   TEXT,          -- latest approved blob_sha checked across batches for conflict detection
    draft_markdown          TEXT NOT NULL,
    extracted_edges         JSONB NOT NULL DEFAULT '[]'::jsonb,
    confidence              DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    review_status           TEXT NOT NULL DEFAULT 'pending' CHECK (review_status IN ('pending', 'approved', 'conflict', 'rejected')),
    target_branch           TEXT,
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (batch_id, wiki_page_id, target_repo_id, target_node_id)
);

CREATE INDEX idx_kb_wiki_mig_target_latest ON kb_wiki_migrations (target_repo_id, target_node_id, updated_at DESC);

-- ============================================================================
-- 3A. EXISTING EVAL SERVICE OWNED TABLES (4 Tables · `legacy_eval` Schema)
-- In Enterprise Stage 1-2a these live in Existing Eval Service DB; in Local Dev
-- Mock they live in `legacy_eval` schema (ZERO cross-DB FKs to BWD `public`).
-- ============================================================================

CREATE TABLE legacy_eval.eval_samples (
    sample_id               TEXT PRIMARY KEY,
    current_version         INTEGER NOT NULL DEFAULT 1,
    source_task_id          TEXT,          -- cross-system reference only (no cross-DB FK)
    lineage_id              TEXT NOT NULL,
    split                   TEXT NOT NULL DEFAULT 'regression',
    product_id              TEXT NOT NULL,
    language                TEXT NOT NULL,
    build_tool              TEXT NOT NULL,
    eval_category_code      TEXT NOT NULL, -- host-only; NEVER mounted into agent container
    difficulty              TEXT NOT NULL CHECK (difficulty IN ('easy', 'medium', 'hard')),
    entry_scenario          TEXT NOT NULL,
    skill_runtime_context   TEXT NOT NULL,
    expected_disposition    TEXT NOT NULL CHECK (expected_disposition IN ('must_fix', 'must_handoff_or_ban')),
    expected_route          TEXT NOT NULL,
    is_must_pass            BOOLEAN NOT NULL DEFAULT FALSE,
    custom_tags             TEXT[] NOT NULL DEFAULT '{}',
    status                  TEXT NOT NULL DEFAULT 'draft_unverified' CHECK (status IN ('draft_unverified', 'active', 'suspect_defect', 'excluded')),
    repro_verified_at       TIMESTAMPTZ,
    avg_duration_min        DOUBLE PRECISION NOT NULL DEFAULT 25.0,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    sample_tier TEXT NOT NULL DEFAULT 'product',
    sample_grade TEXT NOT NULL DEFAULT 'p1_core',
    project_id TEXT,
    repo_id TEXT,
    CONSTRAINT chk_sample_grade CHECK (sample_grade IN ('p0_must_pass','p1_core','p2_extended') AND (sample_grade = 'p0_must_pass') = is_must_pass),
    CONSTRAINT chk_sample_tier CHECK ((sample_tier = 'generic' AND product_id = 'shared' AND project_id IS NULL AND repo_id IS NULL) OR (sample_tier = 'product' AND product_id <> 'shared' AND product_id <> '' AND project_id IS NULL AND repo_id IS NULL) OR (sample_tier = 'project' AND product_id <> 'shared' AND product_id <> '' AND project_id IS NOT NULL AND project_id <> '' AND repo_id IS NULL) OR (sample_tier = 'repo' AND product_id <> 'shared' AND product_id <> '' AND project_id IS NOT NULL AND project_id <> '' AND repo_id IS NOT NULL AND repo_id <> ''))
);

CREATE INDEX idx_eval_samples_dims ON legacy_eval.eval_samples (status, language, build_tool, eval_category_code, difficulty, product_id);
CREATE INDEX idx_eval_samples_tags_gin ON legacy_eval.eval_samples USING GIN (custom_tags);
CREATE INDEX idx_eval_samples_must_pass ON legacy_eval.eval_samples (is_must_pass) WHERE is_must_pass = TRUE AND status = 'active';

CREATE TABLE legacy_eval.eval_sample_versions (
    sample_id               TEXT NOT NULL REFERENCES legacy_eval.eval_samples (sample_id) ON DELETE RESTRICT,
    sample_version          INTEGER NOT NULL,
    problem_input_uri       TEXT NOT NULL, -- isolated input ONLY (baseline code + failure log)
    scoring_spec_json       JSONB NOT NULL, -- host-side scoring criteria, expected_disposition, expected_route
    repro_env_meta          JSONB,
    tags_snapshot           JSONB NOT NULL,
    content_sha256          TEXT NOT NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (sample_id, sample_version)
);

CREATE TABLE legacy_eval.eval_dataset_releases (
    dataset_version         TEXT PRIMARY KEY,
    sample_manifest         JSONB NOT NULL, -- [{sample_id, sample_version}]
    manifest_sha256         TEXT NOT NULL,
    notes                   TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE legacy_eval.eval_runs (
    run_uuid                            TEXT PRIMARY KEY,
    batch_run_id                        TEXT,          -- cross-system ref (NO cross-DB FK to public.eval_batch_manifests); NULL for legacy {eval_id}
    legacy_eval_id                      TEXT,          -- populated ONLY for legacy single-sample API 1 callers
    sample_id                           TEXT NOT NULL,
    sample_version                      INTEGER NOT NULL,
    arm                                 TEXT CHECK (arm IS NULL OR arm IN ('baseline', 'candidate')),
    repeat_idx                          INTEGER CHECK (repeat_idx IS NULL OR repeat_idx >= 1),
    attempt_seq                         INTEGER NOT NULL DEFAULT 1 CHECK (attempt_seq >= 1),
    idempotency_key                     TEXT NOT NULL UNIQUE, -- legacy callers auto-generate 'legacy:<eval_id>:<uuid4>'
    request_payload_sha256              TEXT NOT NULL,
    retry_of_uuid                       TEXT REFERENCES legacy_eval.eval_runs (run_uuid) ON DELETE RESTRICT,
    is_effective_attempt                BOOLEAN NOT NULL DEFAULT TRUE,
    execution_status                    TEXT NOT NULL CHECK (execution_status IN ('queued', 'running', 'completed', 'infra_failed', 'canceled')),
    eval_verdict                        TEXT CHECK (eval_verdict IS NULL OR eval_verdict IN ('pass', 'capability_fail', 'pending_violation_review', 'sample_defect', 'inconclusive')),
    failure_class                       TEXT CHECK (failure_class IS NULL OR failure_class IN ('ENV_INFRA_ERROR', 'SAMPLE_DATA_DEFECT', 'CAPABILITY_FAILURE')),
    actual_sample_version               INTEGER,
    actual_enterprise_bundle_sha256     TEXT,          -- canonical bundle digest from kernel/digests.py
    actual_case_sources                 JSONB NOT NULL DEFAULT '[]'::jsonb,
    agent_outcome                       TEXT,
    zero_mod_verified                   BOOLEAN,
    manifest_parity_verified            BOOLEAN,
    host_receipt_version                TEXT,
    host_receipt_json                   JSONB,
    duration_sec                        INTEGER,
    token_usage                         JSONB,
    artifacts_uri                       TEXT,
    created_at                          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                          TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (sample_id, sample_version) REFERENCES legacy_eval.eval_sample_versions (sample_id, sample_version) ON DELETE RESTRICT,
    CONSTRAINT chk_eval_run_batch_or_legacy
        CHECK (
            (batch_run_id IS NOT NULL AND arm IS NOT NULL AND repeat_idx IS NOT NULL)
            OR (batch_run_id IS NULL AND legacy_eval_id IS NOT NULL)
        )
);

CREATE INDEX idx_eval_runs_batch_pair ON legacy_eval.eval_runs (batch_run_id, sample_id, repeat_idx, arm, is_effective_attempt);
CREATE UNIQUE INDEX idx_eval_runs_attempt_seq
    ON legacy_eval.eval_runs (batch_run_id, sample_id, arm, repeat_idx, attempt_seq)
    WHERE batch_run_id IS NOT NULL;
CREATE UNIQUE INDEX idx_eval_runs_single_effective
    ON legacy_eval.eval_runs (batch_run_id, sample_id, arm, repeat_idx)
    WHERE is_effective_attempt = TRUE AND batch_run_id IS NOT NULL;

-- ============================================================================
-- 3B. BWD OWNED EVALUATION TABLES (2 Tables · BWD `public`)
-- ============================================================================

CREATE TABLE eval_batch_manifests (
    batch_run_id                    TEXT PRIMARY KEY,
    dataset_version                 TEXT NOT NULL, -- verified via EvalServicePort (NO cross-DB FK!)
    dataset_manifest_sha256         TEXT NOT NULL,
    is_standard_release             BOOLEAN NOT NULL DEFAULT TRUE, -- standard v2 batches require the Skill-specific generic and scoped P0 sets
    optimization_goal               TEXT NOT NULL CHECK (optimization_goal IN ('effectiveness', 'efficiency', 'delivery_reliability')),
    baseline_skill_ref              JSONB NOT NULL,
    candidate_skill_ref             JSONB NOT NULL,
    s8b_receipt_id                  TEXT,
    s8b_passed                      BOOLEAN NOT NULL DEFAULT FALSE,
    s8b_generic_skill_sha256        TEXT,
    s8b_enterprise_bundle_sha256    TEXT,
    baseline_snapshot_id            TEXT,
    candidate_snapshot_id           TEXT,
    gate_rule_version               TEXT NOT NULL,
    tag_query_rules                 JSONB NOT NULL,
    frozen_samples                  JSONB NOT NULL, -- includes per-arm versions, repeats, entry, tier, grade and inclusion reasons
    paired_runs                     INTEGER NOT NULL,
    total_executions                INTEGER NOT NULL,
    estimated_container_hours       DOUBLE PRECISION NOT NULL,
    available_concurrency           INTEGER NOT NULL,
    estimated_p95_minutes           INTEGER NOT NULL,
    p95_estimation_basis            TEXT NOT NULL DEFAULT 'heuristic_from_avg' CHECK (p95_estimation_basis IN ('historical_p95', 'heuristic_from_avg')),
    gate_status                     TEXT CHECK (gate_status IS NULL OR gate_status IN ('PASS', 'PENDING_REVIEW', 'BLOCK', 'INCONCLUSIVE')),
    gate_report_json                JSONB, -- includes gate_reasons[] preserving ALL simultaneous triggers
    created_at                      TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at                    TIMESTAMPTZ,
    skill_id TEXT NOT NULL DEFAULT 'ci-self-healing' REFERENCES skills(skill_id) ON DELETE RESTRICT,
    selection_policy_json JSONB,
    retry_of_batch_id TEXT UNIQUE REFERENCES eval_batch_manifests(batch_run_id),
    archived_runs_json JSONB
);
CREATE INDEX idx_eval_batch_manifests_skill_id ON eval_batch_manifests (skill_id);

CREATE TABLE eval_fake_fix_findings (
    finding_id                  TEXT PRIMARY KEY,
    source_type                 TEXT NOT NULL CHECK (source_type IN ('eval_run', 'healing_task')),
    source_ref_id               TEXT NOT NULL,
    batch_run_id                TEXT,
    sample_id                   TEXT,
    repeat_idx                  INTEGER,
    rule_version                TEXT NOT NULL,
    rule_code                   TEXT NOT NULL CHECK (rule_code IN ('WEAKENED_TESTS', 'SKIP_FLAGS_ADDED', 'CI_OR_GATE_TAMPERED', 'TEST_COUNT_DROPPED', 'MANIFEST_OR_ZERO_MOD_VIOLATION')),
    state                       TEXT NOT NULL DEFAULT 'rule_triggered' CHECK (state IN ('rule_triggered', 'confirmed_violation', 'false_positive_waived')),
    evidence_digest             TEXT NOT NULL, -- candidate_diff_sha256 if diff exists, else immutable HostVerificationReceipt / workspace digest
    candidate_diff_sha256       TEXT,          -- nullable for no-diff violations (e.g. unauthorized git commit on must_handoff_or_ban)
    evidence_excerpt            TEXT NOT NULL,
    waiver_reason               TEXT,
    reviewed_by                 TEXT,
    reviewed_at                 TIMESTAMPTZ,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source_type, source_ref_id, rule_code, rule_version, evidence_digest)
);

CREATE INDEX idx_fake_fix_batch_state ON eval_fake_fix_findings (batch_run_id, state);

-- ============================================================================
-- 4. WORKBENCH & RELEASE DOMAINS (9 Tables · BWD `public`)
-- ============================================================================

CREATE TABLE problem_patterns (
    pattern_id                  TEXT PRIMARY KEY,
    primary_category            TEXT NOT NULL,
    title                       TEXT NOT NULL,
    status                      TEXT NOT NULL DEFAULT 'emerging' CHECK (status IN ('emerging', 'persistent', 'rising', 'proposed', 'released_observing', 'resolved', 'not_improved', 'regressed', 'ignored')),
    merged_into_pattern_id      TEXT REFERENCES problem_patterns (pattern_id) ON DELETE RESTRICT,
    representative_fingerprint  TEXT NOT NULL,
    attribution_type            TEXT NOT NULL,
    improvement_layer           TEXT NOT NULL,
    occurrences_4w              INTEGER NOT NULL DEFAULT 0,
    priority_score              DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    linked_release_id           TEXT,
    observation_started_at      TIMESTAMPTZ,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    skill_id TEXT NOT NULL DEFAULT 'ci-self-healing' REFERENCES skills(skill_id) ON DELETE RESTRICT
);
CREATE INDEX idx_problem_patterns_skill_id ON problem_patterns (skill_id);

CREATE INDEX idx_patterns_cat_status ON problem_patterns (primary_category, status);

CREATE TABLE attribution_cards (
    card_id                     TEXT PRIMARY KEY,
    healing_task_id             TEXT NOT NULL UNIQUE REFERENCES healing_tasks (healing_task_id) ON DELETE CASCADE,
    pattern_id                  TEXT REFERENCES problem_patterns (pattern_id) ON DELETE SET NULL,
    primary_category            TEXT NOT NULL,
    reviewed_category           TEXT,
    classification_issue        BOOLEAN NOT NULL DEFAULT FALSE,
    disposition_verdict         TEXT NOT NULL,
    failed_step                 TEXT,
    attribution_type            TEXT NOT NULL,
    root_cause                  TEXT NOT NULL,
    outer_verify_gap            TEXT,
    correct_approach            TEXT,
    improvement_target          JSONB NOT NULL,
    error_fingerprint           TEXT NOT NULL,
    evidence_refs               JSONB NOT NULL DEFAULT '[]'::jsonb,
    confidence                  TEXT NOT NULL CHECK (confidence IN ('high', 'medium', 'low')),
    reused_from_card_id         TEXT REFERENCES attribution_cards (card_id) ON DELETE SET NULL,
    sampled_for_audit_week      TEXT,
    human_audit_accurate        BOOLEAN,
    human_audit_note            TEXT,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_attr_cards_fp ON attribution_cards (error_fingerprint, primary_category);
CREATE INDEX idx_attr_cards_audit_week ON attribution_cards (sampled_for_audit_week) WHERE sampled_for_audit_week IS NOT NULL;

CREATE TABLE pattern_evidence_reviews (
    card_id TEXT NOT NULL REFERENCES attribution_cards (card_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    pattern_id TEXT NOT NULL REFERENCES problem_patterns (pattern_id) ON DELETE RESTRICT,
    source_version TEXT NOT NULL,
    verdict TEXT NOT NULL CHECK (verdict IN ('supports', 'refutes', 'pending')),
    note TEXT NOT NULL,
    reviewed_by TEXT NOT NULL,
    archive JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (card_id, revision)
);

CREATE TABLE workbench_discussions (
    discussion_id TEXT PRIMARY KEY,
    skill_id TEXT NOT NULL REFERENCES skills(skill_id) ON DELETE RESTRICT,
    subject_kind TEXT NOT NULL CHECK (subject_kind IN ('pattern', 'proposal')),
    subject_id TEXT NOT NULL,
    UNIQUE (skill_id, subject_kind, subject_id)
);

CREATE TABLE workbench_discussion_turns (
    turn_id TEXT PRIMARY KEY,
    discussion_id TEXT NOT NULL REFERENCES workbench_discussions(discussion_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal > 0),
    client_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('question','constraint','draft','awaiting_evidence','no_change','external','reopen')),
    state TEXT NOT NULL CHECK (state IN ('queued','running','completed','interrupted')),
    text TEXT NOT NULL,
    owner TEXT,
    week_key TEXT NOT NULL,
    evidence_version TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    context JSONB NOT NULL,
    result JSONB,
    attempt INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (discussion_id, ordinal),
    UNIQUE (discussion_id, actor, client_id)
);
CREATE INDEX idx_discussion_turns_pending ON workbench_discussion_turns(state, created_at);

CREATE TABLE improvement_proposals (
    proposal_id                     TEXT PRIMARY KEY,
    week_key                        TEXT NOT NULL, -- YYYY-Www
    pattern_id                      TEXT REFERENCES problem_patterns (pattern_id) ON DELETE SET NULL,
    title                           TEXT NOT NULL,
    improvement_layer               TEXT NOT NULL,
    risk_level                      TEXT NOT NULL CHECK (risk_level IN ('low', 'medium', 'high')),
    status                          TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 's8a_blocked', 'NEEDS_SPEC_REVIEW', 'pending_review', 'approved', 'rejected', 's8b_verified', 'released')),
    git_diff_text                   TEXT NOT NULL,
    target_files                    TEXT[] NOT NULL DEFAULT '{}',
    recommended_eval_tags           JSONB NOT NULL DEFAULT '{}'::jsonb,
    modifies_profile_disposition    BOOLEAN NOT NULL DEFAULT FALSE,
    affected_eval_sample_ids        TEXT[] NOT NULL DEFAULT '{}',
    s8a_receipt_id                  TEXT,
    spec_review_items               JSONB,
    reviewer_note                   TEXT,
    created_at                      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                      TIMESTAMPTZ NOT NULL DEFAULT now(),
    skill_id TEXT NOT NULL DEFAULT 'ci-self-healing' REFERENCES skills(skill_id) ON DELETE RESTRICT
);
CREATE INDEX idx_improvement_proposals_skill_id ON improvement_proposals (skill_id);

CREATE UNIQUE INDEX idx_proposals_unique_active_week
    ON improvement_proposals (pattern_id, week_key)
    WHERE pattern_id IS NOT NULL AND status <> 'rejected';

CREATE TABLE s8_check_receipts (
    receipt_id                      TEXT PRIMARY KEY,
    stage                           TEXT NOT NULL CHECK (stage IN ('s8a', 's8b')),
    proposal_or_bundle_id           TEXT NOT NULL,
    verified_baseline_json          JSONB NOT NULL,
    cache_reused                    BOOLEAN NOT NULL DEFAULT FALSE,
    generic_skill_sha256            TEXT NOT NULL,
    enterprise_bundle_sha256        TEXT,
    catalog_exit_code               INTEGER NOT NULL,
    drift_detected                  BOOLEAN NOT NULL DEFAULT FALSE,
    blocking_error                  TEXT,
    check_summary_json              JSONB NOT NULL,
    created_at                      TIMESTAMPTZ NOT NULL DEFAULT now(),
    skill_id TEXT NOT NULL DEFAULT 'ci-self-healing' REFERENCES skills(skill_id) ON DELETE RESTRICT,
    returned_for_rework_json JSONB
);
CREATE INDEX idx_s8_check_receipts_skill_id ON s8_check_receipts (skill_id);

CREATE TABLE workbench_proposal_revisions (
    proposal_id TEXT NOT NULL REFERENCES improvement_proposals(proposal_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK (revision > 0),
    turn_id TEXT UNIQUE REFERENCES workbench_discussion_turns(turn_id) ON DELETE RESTRICT,
    request_digest TEXT,
    actor TEXT,
    diff TEXT NOT NULL,
    diff_sha256 TEXT NOT NULL,
    target_repo TEXT NOT NULL,
    base_version TEXT NOT NULL,
    target_files TEXT[] NOT NULL,
    s8a_receipt_id TEXT,
    initial_status TEXT NOT NULL,
    guard JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (proposal_id, revision)
);

CREATE TABLE releases (
    release_id                      TEXT PRIMARY KEY,
    release_kind                    TEXT NOT NULL DEFAULT 'standard' CHECK (release_kind IN ('standard', 'kb_cold_start', 'kb_emergency_disable', 'rollback')),
    status                          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'kb_switched', 'completed', 'rolled_back_auto', 'PENDING_MANUAL_CONFIRM', 'rolled_back_manual', 'failed')),
    pending_operation               TEXT CHECK (pending_operation IS NULL OR pending_operation IN ('activate', 'rollback')),
    batch_run_id                    TEXT REFERENCES eval_batch_manifests (batch_run_id) ON DELETE RESTRICT,
    proposal_ids                    TEXT[] NOT NULL DEFAULT '{}',
    precondition_receipt_json       JSONB,
    is_kb_only                      BOOLEAN NOT NULL DEFAULT FALSE,
    expected_old_skill_version      TEXT,
    expected_old_snapshot_id        TEXT,
    target_skill_version            TEXT,
    target_generic_skill_sha256     TEXT,
    target_enterprise_bundle_sha256 TEXT,
    target_snapshot_id              TEXT NOT NULL REFERENCES kb_snapshots (snapshot_id) ON DELETE RESTRICT,
    kb_switch_receipt               JSONB,
    platform_a_receipt              JSONB,
    manual_confirm_reason           TEXT,
    manual_decision_by              TEXT,
    manual_decision_action          TEXT CHECK (manual_decision_action IS NULL OR manual_decision_action IN ('complete_release', 'rollback_compensate')),
    manual_decision_at              TIMESTAMPTZ,
    rolled_back_to_release_id       TEXT REFERENCES releases (release_id) ON DELETE RESTRICT,
    created_by                      TEXT NOT NULL,
    created_at                      TIMESTAMPTZ NOT NULL DEFAULT now(),
    activated_at                    TIMESTAMPTZ,
    completed_at                    TIMESTAMPTZ,
    skill_id TEXT REFERENCES skills(skill_id) ON DELETE RESTRICT,
    CONSTRAINT chk_release_skill CHECK ((release_kind <> 'standard' OR skill_id IS NOT NULL) AND (release_kind NOT IN ('kb_cold_start','kb_emergency_disable') OR skill_id IS NULL))
);
CREATE INDEX idx_releases_skill_id ON releases (skill_id);

-- Persistent DB-enforced single-open-release lock (covers activations AND active rollbacks!)
CREATE UNIQUE INDEX idx_releases_single_open
    ON releases ((1))
    WHERE status IN ('pending', 'kb_switched', 'PENDING_MANUAL_CONFIRM');

CREATE TABLE release_audit_events (
    event_id                    BIGSERIAL PRIMARY KEY,
    release_id                  TEXT NOT NULL REFERENCES releases (release_id) ON DELETE RESTRICT,
    event_type                  TEXT NOT NULL,
    detail_json                 JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT now()
);
