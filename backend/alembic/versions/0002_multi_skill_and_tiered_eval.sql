SET LOCAL search_path = public;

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

INSERT INTO skills (skill_id, display_name, platform_a_name, git_repo_id, skill_dir, eval_dir,
    sealed_evidence_path, verified_eval_ref, enterprise_repo_id, verified_enterprise_ref, supported_entry_scenarios)
VALUES ('ci-self-healing','CI Self-Healing','ci-self-healing','mini_skill_repo','skills/ci-self-healing',
    'evals/ci-self-healing','evals/ci-self-healing/sealed','refs/bwd/seed','enterprise-configs',
    'refs/bwd/seed',ARRAY['mr_pipeline','local_compile','local_log_download']);
INSERT INTO skill_bindings (binding_id, skill_id, entry_scenario, scope_level)
SELECT 'legacy-global-' || e, 'ci-self-healing', e, 'global'
FROM unnest(ARRAY['mr_pipeline','local_compile','local_log_download']) AS e;

ALTER TABLE healing_tasks
    ADD COLUMN skill_id TEXT NOT NULL DEFAULT 'ci-self-healing' REFERENCES skills(skill_id) ON DELETE RESTRICT,
    ADD COLUMN skill_resolution_source TEXT NOT NULL DEFAULT 'legacy_default',
    ADD COLUMN binding_snapshot_ref TEXT;
UPDATE healing_tasks SET skill_resolution_source = 'legacy_default';
ALTER TABLE healing_tasks
    ADD CONSTRAINT chk_skill_resolution CHECK (skill_resolution_source IN ('ba_explicit','binding_resolved','legacy_default'));
CREATE INDEX idx_healing_tasks_skill_id ON healing_tasks (skill_id);

ALTER TABLE problem_patterns
    ADD COLUMN skill_id TEXT NOT NULL DEFAULT 'ci-self-healing' REFERENCES skills(skill_id) ON DELETE RESTRICT;
CREATE INDEX idx_problem_patterns_skill_id ON problem_patterns (skill_id);

ALTER TABLE improvement_proposals
    ADD COLUMN skill_id TEXT NOT NULL DEFAULT 'ci-self-healing' REFERENCES skills(skill_id) ON DELETE RESTRICT;
CREATE INDEX idx_improvement_proposals_skill_id ON improvement_proposals (skill_id);

ALTER TABLE s8_check_receipts
    ADD COLUMN skill_id TEXT NOT NULL DEFAULT 'ci-self-healing' REFERENCES skills(skill_id) ON DELETE RESTRICT;
CREATE INDEX idx_s8_check_receipts_skill_id ON s8_check_receipts (skill_id);

ALTER TABLE eval_batch_manifests
    ADD COLUMN skill_id TEXT NOT NULL DEFAULT 'ci-self-healing' REFERENCES skills(skill_id) ON DELETE RESTRICT,
    ADD COLUMN selection_policy_json JSONB;
CREATE INDEX idx_eval_batch_manifests_skill_id ON eval_batch_manifests (skill_id);

ALTER TABLE releases
    ADD COLUMN skill_id TEXT REFERENCES skills(skill_id) ON DELETE RESTRICT;
WITH RECURSIVE ancestry(release_id, skill_id) AS (
    SELECT release_id, CASE WHEN release_kind = 'standard' THEN 'ci-self-healing'::text END
    FROM releases WHERE release_kind <> 'rollback'
    UNION ALL
    SELECT r.release_id, a.skill_id FROM releases r JOIN ancestry a
        ON r.rolled_back_to_release_id = a.release_id WHERE r.release_kind = 'rollback'
)
UPDATE releases r SET skill_id = a.skill_id FROM ancestry a WHERE r.release_id = a.release_id;
ALTER TABLE releases
    ADD CONSTRAINT chk_release_skill CHECK ((release_kind <> 'standard' OR skill_id IS NOT NULL) AND (release_kind NOT IN ('kb_cold_start','kb_emergency_disable') OR skill_id IS NULL));
CREATE INDEX idx_releases_skill_id ON releases (skill_id);

ALTER TABLE legacy_eval.eval_samples
    ADD COLUMN sample_tier TEXT NOT NULL DEFAULT 'product',
    ADD COLUMN sample_grade TEXT NOT NULL DEFAULT 'p1_core',
    ADD COLUMN project_id TEXT,
    ADD COLUMN repo_id TEXT;
UPDATE legacy_eval.eval_samples SET sample_tier = CASE WHEN product_id = 'shared' THEN 'generic' ELSE 'product' END,
    sample_grade = CASE WHEN is_must_pass THEN 'p0_must_pass' ELSE 'p1_core' END;
ALTER TABLE legacy_eval.eval_samples
    ADD CONSTRAINT chk_sample_grade CHECK (sample_grade IN ('p0_must_pass','p1_core','p2_extended') AND (sample_grade = 'p0_must_pass') = is_must_pass),
    ADD CONSTRAINT chk_sample_tier CHECK ((sample_tier = 'generic' AND product_id = 'shared' AND project_id IS NULL AND repo_id IS NULL) OR (sample_tier = 'product' AND product_id <> 'shared' AND product_id <> '' AND project_id IS NULL AND repo_id IS NULL) OR (sample_tier = 'project' AND product_id <> 'shared' AND product_id <> '' AND project_id IS NOT NULL AND project_id <> '' AND repo_id IS NULL) OR (sample_tier = 'repo' AND product_id <> 'shared' AND product_id <> '' AND project_id IS NOT NULL AND project_id <> '' AND repo_id IS NOT NULL AND repo_id <> ''));
