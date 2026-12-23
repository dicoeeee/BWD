# BWD External System Ports & Adapter Contracts (`contracts/ports.md`)

> Every external enterprise dependency sits behind a `typing.Protocol` in `backend/src/bwd/ports/`. Domains depend ONLY on these Protocols. Switching from local Mock to Enterprise production requires ONLY implementing `backend/src/bwd/adapters/enterprise/<name>.py` and passing the matching Contract Test Suite.
>
> **Explicitly NOT external Ports**:
> - **KB Embedding & Cross-Encoder Reranking**: owned internally by `domains/kb/_internal/` (`BAAI/bge-small-zh-v1.5` 512-dim + `BAAI/bge-reranker-base` local ONNX + 512-dim CI stub).
> - **Enterprise Output Manifest Validator**: owned locally by `domains/evaluation/_internal/output_spec_validator.py` (declarative schema/rule validator; zero coupling to the MR shell script).

---

## 0. Canonical Digest Specification (Implemented Once in `kernel/digests.py`)

To guarantee S8b, Platform A, and EvalService never disagree on package digests:
- **Algorithm (`compute_tree_digest`)**: walk all tracked/packaged files (strictly excluding `.git/` and `.DS_Store`), sort POSIX relative paths ascending, format each line as `f"{rel_path}\t{posix_mode_octal}\t{file_sha256}\n"` (UTF-8), and compute `sha256` hex digest over the concatenated byte stream.
- **Canonical Field Names** (same algorithm across all mocks and enterprise contract tests):
  - `generic_skill_sha256` — digest of the Git-tracked source at the registered `skill_dir` (verified against the offline `regression` output in S8b);
  - `enterprise_bundle_sha256` — digest of the exact package root, `bundle` for layered Skills and the registered `skill_dir` for standalone Skills (`active_enterprise_bundle_sha256`, `expected_enterprise_bundle_sha256`, `actual_enterprise_bundle_sha256`, `s8b_enterprise_bundle_sha256`, `target_enterprise_bundle_sha256` all refer to this exact value).

---

## 1. `BaPlatformPort` (T+0 Production Self-Healing Data Source)
The MR container shell script reports all task metadata, round artifacts, logs, manifests, and candidate Diffs to **BA**. BWD reads exclusively from BA (never touches MR containers or the shell script).

```python
class BaPlatformPort(Protocol):
    def list_updated_tasks(
        self, cursor: str | None = None, limit: int = 200
    ) -> BaTaskPage:
        """Stable keyset pagination ordered by (ba_updated_at ASC, healing_task_id ASC).
        Guarantees: (1) >200 tasks sharing identical timestamp never drop items;
        (2) delayed reports uploaded days later bump ba_updated_at and are re-discovered;
        (3) caller persists cursor into sync_cursors ONLY after committing the full page."""
        ...

    def get_task_bundle(self, healing_task_id: str) -> BaTaskBundle:
        """Returns task metadata (nullable release_id/bwd_snapshot_id, case_source_type,
        repo_id, mr_iid, outer_final_status, diff_extract_status, click_apply_event,
        optional repro_env_meta) and all rounds with artifact_refs. BaTaskBundle.skill_id is optional
        for real-time ingestion, but enterprise production runners and delayed/post-rebind backfills
        SHOULD supply execution-time skill_id explicitly. When absent on a newly ingested task, BWD
        resolves the primary task repo against active bindings and pins that skill_id immutably; if
        any matching binding (active or inactive) covering (entry_scenario, product_id, project_id,
        primary_repo_id) changed after task execution (task_finished_at or task_started_at) and at
        or before ba_updated_at, BWD raises ConflictError and rolls back the whole page before
        cursor checkpoint. Retry with explicit skill_id. This includes non-winning bindings.
        The interval is (task_finished_at or task_started_at, ba_updated_at]. BWD interprets
        execution times without a UTC offset as UTC for both routing and storage. Explicit
        offsets preserve the instant. ba_updated_at must include its offset. Archived tasks
        retain their first Skill and binding snapshot even when the route later changes.
        An unknown explicit ID or unresolved route rolls back the page before checkpoint.
        Round updates may omit unchanged fields. A new outer_verify_run_id starts a new receipt.
        Its outer_verify_status stays unknown until BA supplies the result for that run.
        An explicit null, empty or whitespace-only ID clears the receipt. Version pipelines
        retain a status-only update only when the round already has a nonblank run ID."""
        ...

    def fetch_artifact_bytes(self, artifact_ref: str) -> bytes:
        """Downloads raw artifact content using BA adapter credentials (never leaks BA creds into domains)."""
        ...
```
- **Mock scenarios**: must cover (1) 201 tasks sharing identical `ba_updated_at` across 2 pages; (2) old task receiving a delayed report 2 days later; (3) Wiki-era task + Round-1 `LOCAL_PASS_OUTER_FAIL` + Round-2 `timeout_30m` missing report & `MANIFEST_ERROR` (`ANTI-02`).

---

## 2. `CodeHostMrPort` (T+3~7+ Per-Repo Human Diff & MR Lifecycle Source)
Human Diffs are NOT stored in BA. BWD queries the enterprise Git / MR platform by globally unique `(repo_id, mr_iid)` and computes human net incremental Diffs **per affected repo**.

```python
class CodeHostMrPort(Protocol):
    def get_mr_lifecycle(self, repo_id: str, mr_iid: str) -> MrLifecycleSnapshot:
        """Returns mr_state (open|merged|closed), merged_at, reverted_event, reverted_at,
        and per-repo commit ranges:
        repo_ranges: list[RepoCommitRange(repo_id, failed_sha, green_sha, source_head_sha, merged_sha)]."""
        ...

    def compute_commit_diff(
        self, repo_id: str, base_sha: str, head_sha: str
    ) -> ComputedGitDiff:
        """Computes unified diff text and modified_files: list[RepoFileRef(repo_id, path)].
        Per-repo human fix diff rule: compare failed_sha -> green_sha; when green_sha is
        unavailable, fall back to failed_sha -> source_head_sha (the MR source branch tip
        verified before merge — NEVER diff directly against target-branch merged_sha, which
        pollutes human diffs with unrelated commits merged onto the target branch)."""
        ...
```
- **Mock scenarios**: 2 independent Git repos both modifying `pom.xml` (distinct per-repo commit ranges + unrelated commit on target branch proving zero target-branch pollution), >7-day delayed merge (`ANTI-02`), manual adopt equivalence, human modification, and replacement.

---

## 3. `PlatformAPort` (Production Skill Distribution)

```python
class PlatformAPort(Protocol):
    def get_active_version(self, skill_name: str) -> PlatformAActiveState:
        """Returns active_version, active_enterprise_bundle_sha256, in_flight: bool."""
        ...

    def upload_and_activate(
        self,
        skill_name: str,
        version: str,
        bundle_archive_path: Path,
        expected_enterprise_bundle_sha256: str,
        idempotency_key: str,
    ) -> PlatformAActivateReceipt: ...

    def rollback_to_version(
        self, skill_name: str, target_version: str, expected_current_version: str
    ) -> PlatformAActivateReceipt: ...
```
- **Mock fault-injection modes (ALL 7 REQUIRED for `ANTI-04`)**:
  1. `normal`: activates cleanly.
  2. `explicit_terminal_failure`: raises `PlatformATerminalError` confirming non-activation → BWD auto-rolls back KB (`rolled_back_auto`).
  3. `timeout_but_activated`: raises `PlatformATimeoutError` while switching to target version + matching `active_enterprise_bundle_sha256` → BWD queries `get_active_version`, completes receipt without rolling back KB.
  4. `timeout_and_old_not_in_flight`: raises `PlatformATimeoutError`; query confirms `active_version == expected_old` AND `in_flight == False` → BWD auto-rolls back KB (`rolled_back_auto`).
  5. `timeout_and_in_flight_old`: query returns old version with `in_flight == True` → BWD holds persistent DB lock in `PENDING_MANUAL_CONFIRM`.
  6. `timeout_and_digest_mismatch`: query returns target version name but mismatched `active_enterprise_bundle_sha256` → BWD holds persistent DB lock in `PENDING_MANUAL_CONFIRM`.
  7. `timeout_and_query_fails` / `timeout_and_third_version`: BWD holds persistent DB lock in `PENDING_MANUAL_CONFIRM`.

---

## 4. `EvalServicePort` (Existing Backend Eval Service — Stage 1/2a Single Writer Boundary)
In Stage 1–2a, the existing backend eval service owns the sample DB, single Celery queue, and `eval_runs` writes. In Local Dev Mock, `EvalServiceMock` writes strictly into PostgreSQL **`legacy_eval` schema** (proving zero cross-boundary SQL joins or FKs from BWD `public`).

```python
class EvalServicePort(Protocol):
    # --- Sample & Dataset Governance ---
    def list_sample_routing(self, refs: tuple[SampleRef, ...] | None = None) -> list[SampleRouting]: ...
    def query_samples(self, request: SampleTagQueryRequest) -> SampleTagQueryResponse:
        """API 3: Dedup overlapping rules by (sample_id, sample_version) taking max(repeats);
        returns deduped_samples, paired_runs, total_executions (paired_runs * 2),
        estimated_container_hours, available_concurrency, estimated_p95_minutes, p95_estimation_basis."""
        ...

    def get_dataset_release(self, dataset_version: str) -> DatasetReleaseRecord: ...
    def upsert_sample(self, request: EvalSampleUpsertRequest, *, actor: SampleWriteScope | None = None) -> EvalSampleVersionRecord: ...
    def patch_sample(self, sample_id: str, request: EvalSamplePatchRequest, *, actor: SampleWriteScope | None = None) -> EvalSampleVersionRecord: ...
    def get_sample_version(self, sample_id: str, sample_version: int) -> EvalSampleVersionDetail:
        """Return that immutable version's content and duration, the sample's production
        provenance and a repro_verified flag backed by evidence for this exact version.
        For production must_fix, also check that the version's input meets current repro rules."""
        ...
    def verify_sample_repro(self, sample_id: str, sample_version: int) -> SampleReproResult: ...
    def get_sample_heatmap(self) -> EvalHeatmapResponse: ...
    def freeze_dataset_release(self, request: DatasetFreezeRequest) -> DatasetReleaseRecord: ...
    def list_dataset_releases(self) -> list[DatasetReleaseRecord]: ...  # Read-only listing (Ticket 16)

    # --- Backward-Compatible Single-Run Trigger & Status (API 1 & API 2) ---
    def trigger_run(self, request: EvalTriggerRequest) -> EvalTriggerResponse:
        """API 1: Supports BOTH legacy {legacy_eval_id} (auto-generates server-side
        idempotency_key='legacy:<eval_id>:<uuid4>') AND BWD batch calls. Must fetch immutable
        (sample_id, sample_version); enforce idempotency_key (same payload -> original run_uuid;
        different payload -> 409 ConflictError)."""
        ...

    def get_run_status(self, run_uuid: str) -> EvalRunStatusResponse:
        """API 2: Split execution_status vs eval_verdict; echo actual_sample_version,
        actual_enterprise_bundle_sha256, duration_sec, token_usage (input/output/cache_read),
        actual_case_sources, AND compact versioned HostVerificationReceipt (v1.0)."""
        ...

    def list_batch_runs(self, batch_run_id: str) -> list[EvalRunStatusResponse]:
        """Read-only listing of ALL attempts in a batch (incl. arm, sample_id, repeat_idx,
        attempt_seq, is_effective_attempt, and superseded prior attempts) so Ticket 09 can
        restrict effectiveness stats to is_effective_attempt=True while scanning ALL executed
        candidate attempts and isolating baseline hits by arm."""
        ...

    def cancel_run(self, run_uuid: str) -> EvalRunStatusResponse:
        """Cancel this attempt and atomically restore the trial's highest non-canceled attempt."""
        ...
```

The service intersects every tag rule with the exact `eligible_refs` supplied by BWD. An omitted fence preserves legacy API 3. An empty array returns zero members. Duplicate matches take the maximum repeat count. BWD obtains the current active pool separately from frozen dataset members, then computes routing and P0 obligations in its own evaluation domain. The mock uses only the four `legacy_eval` tables, including when the registry lives in a different database.

For Workbench policy migrations, `list_sample_routing` projects immutable version refs, entry, tier, ownership, language, build tool and P0 flag. Omitting refs lists current active heads. Explicit refs select only matching versions regardless of head status, with an empty tuple yielding zero rows. Evaluation uses the same Skill fence for these coordinates and for batch selection. Workbench fetches active sample records through API 3 with those exact `eligible_refs` and checks historical routing before reading an individual version.

Sample writes receive `SampleWriteScope` from the authenticated server or an explicit trusted seed caller. A missing actor fails with 403. The sample writer locks the sample ID before reading its head, validates existing and requested ownership against product and project grants and protects existing P0 and generic samples on every edit. With `create_only=True`, `upsert_sample` rejects an existing authorized head with 409. Under the same lock, `patch_sample` checks supplied version and status preconditions before any lifecycle, tag or content write. `append_tags` uses the latest head and preserves distinct tags in order. Request preconditions are excluded from frozen sample data and digests. Reproduction approval, dataset freeze and cancellation remain reviewer operations. BWD verifies a supplied production source through the collector before calling this port.

For generic versions the host derives KB access from the frozen sample, limits retrieval to `internal-public` in `bwd-kb-shared` and records that scope in its case sources. Batch replay checks each arm against its own frozen sample version. Enterprise adapters implement the same constraints with service-local authorization.

The service can still return a completed run while its exact sample version is unavailable. BWD retains the raw service receipt, reports missing verification evidence on refresh, and counts an entry or P0 pass only after it can verify that version.

### Compact Versioned `HostVerificationReceipt` (`receipt_schema_version = "1.0"`)
Large build logs & full diffs stay in `ObjectStoragePort` referenced by URI; the receipt inside API 2 carries structured verifiable facts:
- `receipt_digest: str` (sha256 of canonical receipt payload — used as `eval_fake_fix_findings.evidence_digest` when no candidate diff exists!)
  `sha256(json.dumps(receipt.model_dump(mode="json", exclude={"receipt_digest"}), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()`
- `actual_enterprise_bundle_sha256: str` (canonical digest from `kernel/digests.py`; distinct from S8b's `generic_skill_sha256`)
- `build_exit_code: int | None`, `unit_test_passed: bool | None`, `unit_test_count: int | None`, `baseline_test_count: int | None`, `same_test_suite_executed: bool`
- `actual_route: ExpectedRoute | None`, `agent_outcome: AgentReportOutcome | None`
- `pre_workspace_snapshot_uri: str | None`, `post_workspace_snapshot_uri: str | None` *(JSON payload supports per-repo entries: `repo_id`, `head`, Git index/staging state, `status_porcelain`, `diff_head` digest, and controlled source file fingerprints)*
- `actual_modified_files: list[RepoFileRef]`, `parsed_manifest_files: list[RepoFileRef]`, `manifest_parse_status: ManifestParseStatus`
- `candidate_diff_sha256: str | None`, `candidate_diff_uri: str | None`, `artifacts_uri: str | None` *(optional backward-compatible fields or structured bundle under `artifacts_uri` locate the raw manifest file and bound enterprise output spec for local readback verification without changing `schema.sql`)*

For `diagnose_then_handoff_with_cases`, the host grades the completeness of the handoff report and its recommendations and includes the result in `eval_verdict`. Phase 1 consumes that verdict alongside route and workspace evidence. E1 will align the structured receipt for the report and recommendation content.

`fake_fix_findings` carries the rule, evidence digest and externally reported state. A waiver requires a BWD review with the reviewer, timestamp and reason. An external confirmation can tighten a pending finding. BWD binds the candidate patch only when its digest matches the finding and uses verified patch bytes to fill in missing evidence on a later read.

Ticket 09 local readback uses a JSON object at `artifacts_uri`. Its `spec_uri` identifies the archived enterprise field mapping (`files_key`, `repo_key`, `path_key`). A host that observed the file supplies `manifest_observation="present"` and `manifest_uri` for the original bytes. A host that established its absence supplies `manifest_observation="absent"`, which is sufficient to block on its own. For an observed present file, a missing pointer or an unreadable object supplies insufficient evidence. Older log-only bundles also supply insufficient evidence. Snapshot objects contain a `repos` array (or one repository object) with `repo_id`, `head`, `index_digest`, `status_porcelain`, `diff_head` and `source_fingerprints`. Hosts filter configured delivery and build directories consistently before taking either snapshot. New captures also carry `source_modes`, an optional map from the same paths to integer POSIX `lstat().st_mode` values (file type and permissions). Two legacy captures retain their original comparison. If only one side includes modes, content and Git changes are still actionable and mode evidence is incomplete.

---

## 5. `CorpWikiPort` (Enterprise Wiki Migration & Transition Fallback)

```python
class CorpWikiPort(Protocol):
    def list_pages(self, space_or_urls: list[str]) -> list[WikiPageMeta]: ...
    def get_page(self, page_id: str) -> WikiPageContent:
        """Returns page_id, revision: str | None, content_sha256, title, raw_content, url."""
        ...
    def search_fallback(
        self, query: str, product_id: str, limit: int = 3
    ) -> list[WikiSearchHit]: ...
```

---

## 6. `AgentRuntimePort` (Local Headless / ACP Coding Agent — `icode` in Dev)
Used ONLY for offline asynchronous workbench & Wiki conversion tasks (S4 attribution, S5 semantic match, S7 Git Diff generation, Wiki Markdown drafting). Never called on the online `bwd kb search` hot path.
- **Process boundary rule**: Celery worker prepares its own local worktree & context input files before invoking `AgentRuntimePort`.

```python
class AgentRuntimePort(Protocol):
    def run_structured_task(
        self,
        task_kind: Literal["attribution", "pattern_match", "wiki_convert"],
        prompt: str,
        context_files: list[Path],
        output_schema: dict[str, Any],
        timeout_sec: int = 120,
    ) -> dict[str, Any]: ...

    def generate_git_diff(
        self,
        repo_worktree: Path,
        prompt: str,
        allowed_paths: list[str],
        timeout_sec: int = 300,
    ) -> AgentDiffResult:
        """Runs local coding agent in an isolated git worktree; validates JSON output,
        verifies modified paths stay within allowed_paths, and kills subprocess cleanly on timeout."""
        ...
```
- **Implementations**: `adapters/mock/agent_stub.py`, `adapters/local_agent/icode_adapter.py` (`icode run --agent <BWD_ICODE_AGENT> --workdir <worktree> --json`), `adapters/enterprise/enterprise_agent_adapter.py`.

---

## 7. `SkillEvalHarnessPort` (S8 Offline Suite Runner)

```python
class SkillEvalHarnessPort(Protocol):
    def run_offline_suite(
        self,
        clean_worktree: Path,
        sealed_evidence_dir: Path,
        isolation_output_dir: Path,
        *,
        skill_dir: str = "skills/ci-self-healing",
        eval_dir: str = "evals/ci-self-healing",
        runtime_config: Mapping[str, str] | None = None,
    ) -> S8HarnessRawResult:
        """Runs catalog -> check -> isolation (--output <new_nonexistent_dir>) -> regression;
        sets drift_detected=True ONLY on explicit 'requirement sources changed' error;
        extracts generic_skill_sha256 from regression output."""
        ...
```

---

## 8. Infrastructure Ports (`ObjectStoragePort`, `KbGitPort`, `AuthIdentityPort`)

- **`ObjectStoragePort`**: `put_bytes(key, data) -> uri`, `get_bytes(uri) -> bytes`, `exists(uri) -> bool` (Local: MinIO; Enterprise: S3).
- **`KbGitPort`**:
  - `clone_or_fetch(repo_id)` & `checkout_clean_worktree(repo_id, ref) -> Path`
  - `resolve_commit(repo_id, ref) -> commit_sha` (missing revision raises `NotFoundError`); `read_tree(repo_id, commit_sha) -> dict[path, GitBlob]` returns exact regular tracked blob bytes and object IDs, excluding `.DS_Store`.
  - `last_file_change(repo_id, commit_sha, file_path) -> GitFileChange | None` returns the commit SHA and message of the latest change to that literal path in the pinned commit’s history. A path with no history returns `None`.
  - `list_tracked_files_sha(worktree) -> dict[str, str]` (strictly Git-tracked files, excluding `.DS_Store` & untracked files)
  - `commit_candidate_edit(repo_id, branch, file_path, content, expected_blob_sha: str | None, message, *, expected_base_commit=None, base_repo_id=None) -> GitCommitReceipt` (raises `GitConflictError` on a changed blob, branch head, or supplied CI-validated base). A new product promotion branch can start from the pinned shared repository base so the proposed commit includes only public history.
    - Setting `base_repo_id=repo_id` creates a new branch from the exact local commit `expected_base_commit`, independent of main. An existing branch or concurrent creation conflicts. A different base repository still requires its pinned main for promotion. Omitting the base repository keeps the usual candidate-head or main comparison.
  - `verified_enterprise_commit(skill_repo, skill_commit, enterprise_repo, enterprise_ref)` returns an exact enterprise Git commit. A verified candidate supplies its packaged `bundle/enterprise` tree. For an unbundled Skill, the configured verified enterprise ref supplies the baseline.
  - `open_worktree(repo_id, ref)` owns a detached checkout for the duration of a context manager. `apply_diff(tree, diff, allowed)` verifies the exact changed path set and commits on detached HEAD. `commit_files(tree, paths, message)` pins the reviewed catalog or assembled package. Both return commit IDs for the new detached revisions.
  - `create_immutable_tag(repo_id, ref, tag_name, message) -> GitTagReceipt`
  - `create_promotion_pr(source_repo_id, target_repo_id, branch, title, body, *, expected_head_sha=None) -> PromotionPrReceipt` (when provided, the PR must reference that exact sanitized head).
  - `diff_between_commits(repo_id, file_path, from_sha, to_sha) -> str`
- **`AuthIdentityPort`**: `resolve_caller(headers_or_ctx) -> TrustedCallerIdentity(user_id, allowed_products, allowed_projects, is_bwd_reviewer)`.

### Ticket 18 · DiscussionAgentPort

The worker calls `run(workspace, external_id, prompt)` with server-selected, versioned evidence and permitted target files. The adapter returns visible answer text, citation IDs, proposed replacements and a session receipt. The host constructs and checks the actual Diff. The local iCode adapter uses ACP over stdio, a dedicated tool-free profile, and a private work directory. Restoring a session is separate from sending a prompt. The stub is explicitly identified as an offline demo. Worker identities are refreshed via the auth provider's trusted `resolve_user` lookup before execution and publication.

A workbench discussion reference may include the frozen `batch_run_id` and `run_uuid` of a failed evaluation. The host supplies authorized sample and version identifiers, effective verdict, relevant check results and the reviewer’s return reason. Raw logs, object-store locations and case content are excluded.
