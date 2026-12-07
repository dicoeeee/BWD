# BWD AI-Native Architecture & Module Boundaries

> This document defines the repository structure, strict unidirectional dependency rules for both `backend/` and `web/`, deep-module boundaries, and the enterprise adapter switching model.

## 1. Repository Layout (Dual-App Monorepo)

```text
BWD/
├── AGENTS.md                        # Codex operating rules & pointers
├── Makefile                         # Single unified command surface
├── docker-compose.yml               # Local PostgreSQL(pgvector) + Redis + MinIO
├── .env.example                     # All configurable env vars (mock/enterprise switches)
├── 01_phase1_design/                # Frozen Phase 1 architecture & product specs
├── docs/
│   └── architecture.md              # This file
├── contracts/                       # Single source of truth shared by backend & web
│   ├── enums.md                     # All canonical enums across all 4 design docs
│   ├── db/schema.sql                # Canonical PostgreSQL 16 + pgvector DDL
│   ├── ports.md                     # External system Port Protocols & fault-injection specs
│   └── api.md                       # HTTP API, Eval API 1–3, and CLI/MCP contracts
├── backend/
│   ├── pyproject.toml               # uv deps, ruff, mypy, pytest, import-linter config
│   ├── alembic/                     # Database migrations matching contracts/db/schema.sql
│   └── src/bwd/
│       ├── kernel/                  # L1 Shared Kernel (enums, DTOs, errors, settings, db, auth ctx, logging)
│       ├── ports/                   # L2 External Port Protocols (pure typing.Protocol, zero SDKs)
│       ├── adapters/                # L2 External Adapter implementations
│       │   ├── mock/                #    Default local mocks (with deterministic fault injection)
│       │   ├── local_agent/         #    Local Headless/ACP Coding Agent adapter (supports `icode`)
│       │   └── enterprise/          #    Enterprise adapter stubs (fill in during enterprise rollout)
│       ├── domains/                 # L3 Deep Domain Modules (each exposes ONLY `facade.py`; private code in `_internal/`)
│       │   ├── collector/           #    facade.py + _internal/ (BA T+0 4-layer ingestion, CodeHost MR diff backfill, 6-chapter parser, S2 signals)
│       │   ├── kb/                  #    facade.py + _internal/ (Git CI validator, idempotent Indexer, 5-filter search, local 512d embed/rerank, Wiki migration)
│       │   ├── evaluation/          #    facade.py + _internal/ (Tag query + dedup/capacity, batch manifest, OutputSpecValidator, zero-mod, anti-fake-fix, gate)
│       │   ├── workbench/           #    facade.py + _internal/ (S3 bucketing, S4 attribution + fingerprint reuse, S5-S6 Pattern Library, S7 Diffs, S8a/S8b)
│       │   └── release/             #    facade.py + _internal/ (release_id pre-persist, DB lock, BWD->Platform A switch, PENDING_MANUAL_CONFIRM, rollback, live stats)
│       └── apps/                    # L4 Thin Presentation & Composition Roots
│           ├── bootstrap.py         #    Sole production entry into adapters from another package
│           ├── api/                 #    FastAPI routers (thin HTTP translation + OpenAPI export)
│           ├── worker/              #    Celery app & periodic/async task entrypoints
│           └── cli/                 #    Reserved empty stub (standalone `bwd kb` CLI/MCP deferred to a separate client repo; kept empty to preserve arch guard)
├── web/
│   ├── DESIGN_SYSTEM.md             # Visual tokens, AntV G6 v5 graph styling, Playwright screenshot rules
│   ├── package.json                 # pnpm deps, ESLint boundary rules, Playwright scripts
│   └── src/
│       ├── lib/                     # L1 Formatting, cn(), query client, theme helper, tokens.css
│       ├── api/                     # L1 Generated `schema.d.ts` + typed HTTP client wrapper
│       ├── components/              # L2 Reusable UI (`ui/` shadcn primitives, `graph/` AntV G6 v5 wrapper, `diff/`, `charts/`, `table/`, `markdown/`)
│       ├── features/                # L3 5 independent feature slices (`overview/`, `kb/`, `workbench/`, `evaluation/`, `audit/`)
│       └── app/                     # L4 Router, 5-menu Shell, `?embed=1` layout, providers
├── fixtures/                        # Plain non-.git source trees ONLY (never commit nested .git repos!)
│   ├── mini_skill_repo/             # Fast 0.1s simulated skill/eval source tree (git-inited into .local_runtime/ or tmp)
│   ├── kb_repos/                    # Sample bwd-kb-shared + 2 product repo source trees with cross_links.yaml
│   └── ba_and_mr_samples/           # Realistic T+0 BA payloads, analysis-fix.md, Wiki pages, MR diffs
├── scripts/
│   ├── seed_demo.py                 # One-command full local demo data seeding
│   └── export_openapi.py            # Export FastAPI schema -> contracts/api/openapi.json
├── tasks/                           # Tracer-bullet tickets for Codex + STATUS.md
└── artifacts/acceptance/            # Playwright screenshots & acceptance verification outputs
```

---

## 2. Backend 4-Layer Unidirectional Rules (Enforced by `import-linter`)

```mermaid
flowchart TB
  L4["L4: bwd.apps.*<br/>(api / worker / cli / bootstrap)"]
  L3["L3: bwd.domains.*<br/>(collector / kb / evaluation / workbench / release)"]
  L2P["L2a: bwd.ports.*<br/>(Pure Protocols)"]
  L2A["L2b: bwd.adapters.*<br/>(mock / local_agent / enterprise)"]
  L1["L1: bwd.kernel.*<br/>(enums / dtos / db / settings / logging)"]

  L4 -->|"calls facade.py only"| L3
  L4 -->|"bootstrap.py ONLY"| L2A
  L4 --> L1
  L3 -->|"depends on abstraction"| L2P
  L3 --> L1
  L2A -->|"implements"| L2P
  L2A --> L1
  L2P --> L1
```

### Hard Executable Architecture Contracts (`import-linter` + `grimp` pytest guard in `backend/tests/arch/test_layer_boundaries.py`)
The invariants below are enforced automatically on every `make arch-check`:
1. **Strict top-down layers**: `bwd.apps` → `bwd.domains` → `bwd.ports` → `bwd.kernel`. No upward imports.
2. **Port & Adapter isolation**:
   - `bwd.adapters.*` **MUST NOT** import `bwd.domains.*` or `bwd.apps.*`;
   - `bwd.ports.*` **MUST NOT** import `bwd.adapters.*`, `bwd.domains.*`, or `bwd.apps.*`;
   - Domains reach infrastructure through ports. Direct and transitive dependencies on `bwd.adapters`, `minio`, `boto3`, `botocore`, `celery`, and `redis` are forbidden.
   - **Direct-adapter sole-entrypoint rule**: outside the adapter package, **ONLY `bwd.apps.bootstrap`** may have a direct import edge into `bwd.adapters.*` (so `apps.api → apps.bootstrap → adapters` passes, while both direct `apps.api → adapters` AND bypass chains like `apps.api → apps.helpers → adapters` immediately FAIL!).
3. **Domain encapsulation (`_internal/` isolation)**:
   - Every domain splits into `bwd.domains.<X>.facade` (public) and `bwd.domains.<X>._internal.*` (private);
   - No module outside `bwd.domains.<X>` may directly import `bwd.domains.<X>._internal.*` (verified by `grimp` direct-import check + `import-linter` with `allow_indirect_imports = True`).
4. **Domain acyclic hierarchy** (enforced as layered contract):
   - Tier 3 (top): `bwd.domains.release` & `bwd.domains.workbench` (independent peers — neither imports the other; post-release workbench state updates are coordinated by `apps/worker`)
   - Tier 2: `bwd.domains.evaluation` (may import `collector.facade` and `kb.facade`; NEVER `workbench` — S8b evidence travels via `kernel` DTO / `eval_batch_manifests` populated by `apps/`)
   - Tier 1 (bottom): `bwd.domains.kb` & `bwd.domains.collector` (zero dependencies on other domains; `PAT-*` graph anchors preserve snapshot original `pattern_id`s, and `apps/api` enriches live titles via `workbench.facade`).
5. **Lightweight pure CLI boundary (reserved)**: `bwd.apps.cli` **MUST NOT** import `bwd.apps.bootstrap`, `bwd.domains.*`, ORM, ONNX/ML, object storage, Redis, Celery, FastAPI or Uvicorn libraries. Standalone `bwd kb` CLI and MCP client development is deferred out of this repository (to a dedicated single-binary client repo consuming `/api/v1/kb/tools/*` via OpenAPI); keep `bwd.apps.cli` empty here.

### Internal Seams (Deliberately Kept Inside Domains, NOT External Adapters)
Per deep-module design (`One adapter = internal seam; two real external environments = top-level Port`):
- **KB Local Embedding & Cross-Encoder Reranking (`domains/kb/_internal/embedding.py`, `domains/kb/_internal/reranker.py`)**: Company has no external Embedding/Rerank service. Locked Phase 1 local models: **`BAAI/bge-small-zh-v1.5` (`vector(512)`, ~95 MB CPU/ONNX)** + **`BAAI/bge-reranker-base` (~278M params CPU/ONNX)** loaded strictly from configured local offline path (`BWD_KB_MODEL_DIR` + pinned SHA256). CI unit mode (`BWD_KB_MODEL_MODE=stub`) generates deterministic **512-dim** vectors matching the same `vector(512)` schema; switching embedding model MUST increment `indexer_version` and rebuild `kb_blobs`.
- **Enterprise Output Manifest Validator (`domains/evaluation/_internal/output_spec_validator.py`)**: Zero coupling to the MR pipeline shell script. Reads a declarative manifest spec config (`enterprise_output_spec.yaml` / JSON Schema) and validates manifest syntax, legitimate-empty manifests, missing manifests, and exact file-set equality against actual net modified source files purely locally.

### Evaluation Data & Queue Ownership by Stage (Preventing Split-Brain Writes & Cross-DB FKs)

Because Stage 1–2a separates Existing Eval Service DB from BWD DB, **`contracts/db/schema.sql` intentionally has ZERO cross-boundary foreign keys** between the two ownership groups. Cross-system links store `(dataset_version, dataset_manifest_sha256)` and `batch_run_id` and verify integrity via `EvalServicePort`:

| Stage | Existing Eval Service Tables (`eval_samples`, `eval_sample_versions`, `eval_dataset_releases`, `eval_runs`) | BWD Tables (`eval_batch_manifests`, `eval_fake_fix_findings`) |
|---|---|---|
| **Local Dev / CI (`mock`)** | Isolated in separate PostgreSQL schema **`legacy_eval`** written ONLY by `EvalServiceMock` (proving `domains/evaluation` never performs direct cross-boundary SQL joins or writes!) | Standard **`public`** schema written by `domains/evaluation` |
| **Enterprise Stage 1 & 2a** | **Owned exclusively by Existing Eval Service** (separate DB + single Celery queue); BWD reads/mutates samples & runs ONLY via `EvalServicePort` | **Owned exclusively by BWD** (batch manifests, paired gate verdicts, 3-state fake-fix findings) |
| **Enterprise Stage 2b** | Migrated into BWD PG + Celery (incremental data migration of existing rows); legacy `{eval_id}` compatibility & idempotency regression verified | Owned by BWD (identical API & idempotency keys throughout 2a → 2b) |

---

## 3. Frontend 4-Layer Unidirectional Rules (Enforced by ESLint `boundaries`)

```mermaid
flowchart TB
  F4["L4: web/src/app/<br/>(Router, 5-Menu Shell, ?embed=1, Providers)"]
  F3["L3: web/src/features/<br/>(overview | kb | workbench | evaluation | audit)"]
  F2["L2: web/src/components/<br/>(ui/ | graph/ | diff/ | charts/ | table/ | markdown/)"]
  F1["L1: web/src/api/ & web/src/lib/<br/>(Generated OpenAPI types, fetch client, tokens.css)"]

  F4 --> F3
  F4 --> F2
  F4 --> F1
  F3 --> F2
  F3 --> F1
  F2 --> F1
```

- **Zero cross-feature private imports**: `features/kb/*` cannot import from `features/workbench/*`. Shared cross-domain UI lives in `components/`.
- **Graph engine isolation**: Only `web/src/components/graph/KnowledgeGraph.tsx` imports `@antv/g6`. All feature pages pass plain `{ nodes, edges, centerNodeId, onNodeClick, onNodeDoubleClick, onEdgeClick }` props so the graph renderer stays swappable without touching business pages.
- **Embed mode contract**: Detecting `?embed=1` in `app/Shell.tsx` hides the left sidebar and global top bar while preserving deep-link route content, drawer interactions, and theme tokens.

---

## 4. Enterprise Switching & Rollout Model

Every external system is bound in `backend/src/bwd/apps/bootstrap.py` using global `BWD_ADAPTER_MODE=mock|enterprise` plus optional per-adapter overrides (an empty per-adapter env var resolves strictly from the global column below):

| Per-Adapter Env Var | When `BWD_ADAPTER_MODE=mock` | When `BWD_ADAPTER_MODE=enterprise` | Other Valid Overrides | Target Adapter |
|---|---|---|---|---|
| `BWD_BA_ADAPTER` | `mock` | `enterprise` | — | `BaPlatformPort` (T+0 BA raw artifacts, logs, reports, click events) |
| `BWD_CODE_HOST_ADAPTER` | `mock` | `enterprise` | — | `CodeHostMrPort` (T+3~7+ per-repo MR commit ranges & human Diffs) |
| `BWD_PLATFORM_A_ADAPTER` | `mock` | `enterprise` | — | `PlatformAPort` (Skill upload, activate, query active version, rollback) |
| `BWD_EVAL_SERVICE_ADAPTER` | `mock` | `enterprise` | `internal` (Stage 2b) | `EvalServicePort` (Existing backend eval API 1–3 & sample governance) |
| `BWD_CORP_WIKI_ADAPTER` | `mock` | `enterprise` | — | `CorpWikiPort` (Wiki bulk migration + master-slave fallback lookup) |
| `BWD_AGENT_RUNTIME_ADAPTER` | `stub` | `enterprise_acp` | `icode` (local dev) | `AgentRuntimePort` (Headless CLI / ACP Coding Agent for S4/S5/S7/Wiki) |
| `BWD_SKILL_HARNESS_ADAPTER` | `mini_fixture` | `real_repo` | — | `SkillEvalHarnessPort` (S8a/S8b execution on `evals/ci-self-healing`) |
| `BWD_STORAGE_ADAPTER` | `minio` | `s3` | — | `ObjectStoragePort` |
| `BWD_KB_GIT_ADAPTER` | `local_bare` | `enterprise_git` | — | `KbGitPort` (`bwd-kb-shared` + `bwd-kb-<product>` + candidate Skill tags) |
| `BWD_AUTH_ADAPTER` | `mock_header` | `enterprise_sso` | — | `AuthIdentityPort` (Trusted `product` / `project` identity for `access_scope`) |

**Port Contract Test Rule**: Every Port in `backend/ports/` has a shared contract test suite under `backend/tests/contracts/`. During development it runs against `adapters/mock/`. When implementing any `adapters/enterprise/*.py`, run the **same** contract test suite against a staging endpoint before flipping the env var.

---

## 5. Observability & Air-Gapped Readiness

- **Health endpoints**: `GET /healthz` (process liveness) and `GET /readyz` (PG + Redis + MinIO/S3 connectivity + adapter mode summary).
- **Structured JSON logging**: Every log line carries `request_id`, and where applicable `healing_task_id`, `batch_run_id`, `snapshot_id`, or `release_id`.
- **Offline / Air-gapped safety**:
  - `uv.lock` and `pnpm-lock.yaml` committed; pin exact Node 22 LTS, `pnpm`, and Vite 6 patch versions; zero runtime calls to public internet CDNs; local font fallbacks only.
  - Pre-bake local ONNX model weights (`BAAI/bge-small-zh-v1.5` + `BAAI/bge-reranker-base` tokenizer/weights), Playwright Chromium + Linux system libs, CJK fonts (`Noto Sans CJK SC` / `WenQuanYi`), and Shiki language grammars into offline CI/deployment images.
  - PostgreSQL extensions (`vector`, `pg_trgm`) are pre-installed by a privileged DBA role in enterprise environments; Alembic migrations use `CREATE EXTENSION IF NOT EXISTS` safely only when permitted or verify extension presence.
