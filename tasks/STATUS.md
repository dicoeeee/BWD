# BWD Phase 1 Codex Execution Tracker (`tasks/STATUS.md`)

> **Single-Ticket 3-Way Acceptance Gate**: Work strictly **one ticket at a time** whose `Blocked by` tickets are all `done`. After completing implementation and all local checks, set the ticket status below to **`in_review`** (NOT `done`) and **STOP** for 3-way acceptance (Architect Agent + Independent Review Agent + Human). Only after explicit sign-off is the ticket marked `done`, committed as a clean Git checkpoint, and the next ticket unlocked.

## Status Lifecycle
`ready-for-agent` → `in_progress` → `in_review` *(Codex stops here for 3-way acceptance)* → `done` *(signed off & committed)*

## Dependency Flow

```mermaid
flowchart LR
  T01["01 Scaffold & Guardrails"] --> T02["02 Kernel, DDL & Fixtures"]
  T02 --> T03["03 Ports, Mocks & icode"]
  T03 --> T04["04 Collector T+0 BA & Parser"]
  T04 --> T05["05 MR Diff Backfill & ANTI-02"]
  T03 --> T06["06 KB Git Indexer & Graph"]
  T06 --> T07["07 KB 5-Filter Tools & ANTI-03"]
  T05 --> T08["08 Eval Tags & Batch Manifest"]
  T07 --> T08
  T08 --> T09["09 Verifiers, Gate & ANTI-01"]
  T05 --> T10["10 Attribution & Pattern Lib"]
  T07 --> T10
  T09 --> T11["11 Proposals & S8a/S8b"]
  T10 --> T11
  T09 --> T12["12 Release Orchestrator & ANTI-04"]
  T11 --> T12
  T05 --> T13["13 Web Shell, ① Overview, ⑤ Audit"]
  T10 --> T13
  T12 --> T13
  T07 --> T14["14 Web ② KB, G6 Graph & Wiki"]
  T13 --> T14
  T11 --> T15["15 Web ③ Workbench & Diff"]
  T13 --> T15
  T09 --> T16["16 Web ④ Eval & Release Center"]
  T12 --> T16
  T13 --> T16
```

## Ticket Status Board

| ID | Milestone | Ticket | Blocked By | Hard Gate / Red-Line | Status | Verification & Artifacts |
|---|---|---|---|---|---|---|
| `01` | M0 | [01-repo-scaffold-and-local-infra.md](./01-repo-scaffold-and-local-infra.md) | None | `make up`, `make api-dev`, `/readyz` (`200` & `503`), `grimp` 6 rules + 5 negative tests, `make test`, `make openapi` | `done` | 2026-12-04 三方验收签收通过（含返工 + 4 项收口微调）。默认终端 `make arch-check`（合约 7/7、grimp 7/7、ruff/mypy/ESLint 0 错），`make test` **38 passed**，`make openapi` & `make web-verify` 2/2；真实 PG `pg_sleep(8)` 2.007s 返回 503 并关连接，Celery 父子进程（含 import 期日志）100% JSON。[验收包及实跑日志](../artifacts/acceptance/01/README.md) · [返工文件清单](../artifacts/acceptance/01/rework/files.txt) |
| `02` | M0 | [02-kernel-db-schema-and-seed.md](./02-kernel-db-schema-and-seed.md) | `01` | 27 tables (`23 public + 4 legacy_eval`, 0 cross-schema FKs), `vector(512)`, `kernel/digests.py`, all `CHECK`s, plain non-`.git` fixtures | `done` | 2026-12-05 四方独立验收签收通过（0 P0/P1）。共享内核 56 枚举/239 值、27 表 ORM 与冻结迁移三路目录全量一致（46 CHECK / 11 RESTRICT / 5 部分唯一索引）、46 篇 KB 条目及三产品种子（0 嵌套 `.git`）。`make db-migrate` 23/4→0/0→23/4，`make arch-check` 7/7 合约 & 7/7 grimp，`make test` **166 passed**。[自验与命令日志](./02-kernel-db-schema-and-seed.md#2026-12-04-本地自验与三方验收交接) · [专项 131 项](../artifacts/acceptance/02/pytest-details.log) · [改动清单](../artifacts/acceptance/02/files.txt) |
| `03` | M0 | [03-ports-mocks-and-contract-tests.md](./03-ports-mocks-and-contract-tests.md) | `02` | Sub-step A/B: all Port contracts, 7 Platform A fault modes, `legacy_eval` EvalMock, `icode` subprocess guard | `done` | 2026-12-05 四方验收及 P1 返工复核签收通过（0 P0/P1）。十端口 Protocol、不可变 DTO、本地 Mock、企业 Stub、`legacy_eval` 独立 EvalMock、`icode` 隔离工作树（禁 `FETCH_HEAD`/reflog + 源仓及关联 Git 元数据只读防篡改校验）、`bootstrap.py` 全量装配，以及 02 带入的三项 P2 收口全部闭环。`make arch-check` 7/7 合约 & 7/7 grimp（94 文件 mypy 0 错）；`make test` **276 passed, 1 skipped**；`pytest backend/tests/contracts` **129 passed, 1 skipped**（含 `test_agent_runtime` **41 passed, 1 skipped**，覆盖普通仓与 linked worktree 12 项新增回归）。[架构日志](../artifacts/acceptance/03/arch-check.log) · [全量日志](../artifacts/acceptance/03/test.log) · [逐端口明细](../artifacts/acceptance/03/contracts.log) · [Agent 专项](../artifacts/acceptance/03/agent-runtime.log) |
| `04` | M1 | [04-collector-t0-ba-ingestion-and-parser.md](./04-collector-t0-ba-ingestion-and-parser.md) | `03` | BA keyset cursor persisted in `sync_cursors` (201 same-ts & delayed report), `compute_lineage_id`, Celery beat sync, scoped `/audit` | `done` | 2026-12-06 验收及收口微调签收通过。`domains/collector` 整页提交后写游标、内容寻址归档与 4 层表、6 章节解析（含单对象带标题、去普通词误拦截、否定词、句级排除、多对象禁修隔离与 `invocation_id` 轮次核对）、reviewer 触发与双重范围隔离审计、Celery beat 300s 调度、`seed_demo --reset` 清理 demo 派生行。`make arch-check` 7/7 合约 & 7/7 grimp（100 文件 mypy 0 错），全量测试 **320 passed, 1 skipped**（首跑 319 passed + 修正 `test_demo_seed` 断言后 `tests/test_demo_seed.py` 10 passed），`make openapi` 与 `make web-verify` 通过。[架构日志](../artifacts/acceptance/04/arch-check.log) · [全量日志](../artifacts/acceptance/04/test.log) · [专项日志](../artifacts/acceptance/04/collector.log) · [OpenAPI 日志](../artifacts/acceptance/04/openapi.log) |
| `05` | M1 | [05-collector-mr-diff-backfill-and-s2-signals.md](./05-collector-mr-diff-backfill-and-s2-signals.md) | `04` | CodeHost per-repo `repo_ranges[]` (0 target-branch pollution), Celery beat backfill, **`ANTI-02`** (4-tag set) | `done` | 2026-12-06 三方验收及返工复核签收通过（0 P0/P1；M1 完成）。本地交接（`skip`/`not_applicable`）覆盖存量回算，逐行 Diff 锚定失败提交的原文件行号。普通 `make seed` 与定时回补在同一事务原子写入 MR 生命周期、逐仓 SHA、人工净 Diff、采纳标签和相似度（并校验未合入快照不含合入元数据）。`demo-beta` 从 `open` 到 `merged` 后得到 `ACCEPTED_CLICK / 1.0`，随后回补更新 0 条。BA 回执更正时按归档 Diff 重算。先 `sync_ba()` 再普通 `make seed`，360 条历史 MR 和 14 条规则命中齐全，自定义 `skill_version` 保留，重复 seed 幂等。五周样例共 363 个任务、409 轮、363 条 MR，覆盖 10 类信号、5 个后验标签与 `N/A`。`make arch-check` 7/7 合约、7/7 架构测试、104 个文件 mypy 通过，Ruff 和 ESLint 通过。`make test` **358 passed, 1 skipped**（可选 iCode 实机烟测）。S2、回补、HTTP 与 seed 专项 **37 passed**。`make openapi`、`make web-verify` 和 ANTI-02 独立验证均通过。[改动清单](../artifacts/acceptance/05/files.txt) · [种子实跑](../artifacts/acceptance/05/seed.log) · [入库分布](../artifacts/acceptance/05/seed-coverage.log) · [ANTI-02](../artifacts/acceptance/05/anti-02.log) · [S2 与回补](../artifacts/acceptance/05/s2-backfill.log) · [架构](../artifacts/acceptance/05/arch-check.log) · [全量](../artifacts/acceptance/05/test.log) · [OpenAPI](../artifacts/acceptance/05/openapi.log) · [Web](../artifacts/acceptance/05/web-verify.log) |
| `06` | M2 | [06-kb-git-indexer-and-snapshot-graph.md](./06-kb-git-indexer-and-snapshot-graph.md) | `03` | Static Git CI (8-edge matrix + mandatory `access_scope`), declaring-file permission check, `PAT-*` anchor, 7 index scenarios | `done` | 2026-12-06 四方验收及返工复核签收通过（0 P0/P1）。基线 `3dd207d`，交付多仓静态 CI（含 `shared → product` 反向跨仓边拦截与正文裸 GitLab Token 检测）、幂等复合快照索引（含 `kb.compose` 已确认基线继承、普通 seed 基线保护与历史 `ready` 快照重新准入）、三点边校验（含声明文件权限）、`PAT-*` 原始锚点、6 个 HTTP 操作与演示快照。`make arch-check` 7/7 契约、7/7 架构测试、112 个文件通过 mypy，Ruff 与 ESLint 通过。`make test` **419 passed, 1 skipped**（可选 iCode 实机烟测；增量静态准入 `tests/kb/test_admission.py` **36 passed**）。`make kb-ci` 校验 49 个成员与 30 个词表节点。`make web-verify`、`make openapi` 和普通 `make seed` 通过。[本轮验收日志](../artifacts/acceptance/06/README.md#本轮复审返工) · [上轮 P1 记录](../artifacts/acceptance/06/README.md#两项-p1-返工) · [改动清单](../artifacts/acceptance/06/files.txt) |
| `07` | M2 | [07-kb-retrieval-pipeline-and-cli-mcp.md](./07-kb-retrieval-pipeline-and-cli-mcp.md) | `06` | Sub-step A/B: 5 filters, 512d + `bge-reranker-base`, 6 `/kb/tools/*` HTTP endpoints + shared `wiki_search` budget, human `/kb/search`, multi-batch Wiki, **`ANTI-03`** *(standalone CLI/MCP deferred to external client repo)* | `done` | 2026-12-07 四方验收及返工复核签收通过（0 P0/P1；M2 完成）。基线 `de89184`，交付 5 项统一过滤检索与离线 ONNX 本地模型（`stub` + `local_onnx` 双模式）、6 个 Agent HTTP 工具端点与人类 Web 搜索、按 `(run_id, failure_object_key)` 共享 BWD+Wiki 预算（含 `408` 超时回滚不启预算）、多批次 Wiki 迁移抽检门禁与 `KbGitPort.last_file_change` 路径级提交归属校验，并对齐 `reject` 契约（`apps/cli/` 保持空占位）。`make arch-check` 7/7 契约、7/7 架构测试、mypy **125 文件** 0 错，Ruff 与 ESLint 通过；`make test` **439 passed, 1 skipped**（可选 iCode 实机烟测），`test_kb_git.py` 5 passed，24 题基准三组 `Recall@3 = 24/24`；`make openapi`、`make web-verify` 通过。[本轮验收](../artifacts/acceptance/07/README.md#2026-12-07-评审返工) · [改动清单](../artifacts/acceptance/07/files.txt) |
| `08` | M3 | [08-eval-samples-tags-and-batch-manifest.md](./08-eval-samples-tags-and-batch-manifest.md) | `05, 07` | Separate `legacy_eval` schema test, auto-include full MustPass, API 3 `paired_runs/total_executions/2.5h`, legacy `{eval_id}` | `done` | 2026-12-07 四方验收及 3 轮返工复核签收通过（0 P0/P1；M3 1/2 完成）。基线 `1408b89`，交付 `legacy_eval` 隔离样本管理与复现准入、API 1–3 多标签查询与容量估算（3 对/6 次/2.5h）、提交前冻结清单与断点重放、取消重试有效尝试恢复、双臂策略迁移绑定及 `ds-v1.0` 演示集（96 活跃样本）；三轮返工闭环含冻结批次 API 1 校验、历史基线按当前规则复现校验、`source_task_id` 继承与回显、双臂耗时累加、缺输入排除、`regression` 分片、重提 JSON 类型严格比对（区分 `true`/`1`）及单快照并发全量冻结（`#1` Phase 1 评测读内部共享已入契约，`#3` 留档 P2）。`make arch-check` 7/7 契约、7/7 架构测试、mypy（**132 文件**）、Ruff 与 ESLint 通过；`make test` **516 passed, 1 skipped**（可选 iCode 实机烟测）；并发与二审边界专项 **19 passed**。[三审验收包](../artifacts/acceptance/08/rework-3/README.md) · [本轮改动](../artifacts/acceptance/08/rework-3/files.txt) · [二审记录](../artifacts/acceptance/08/rework-2/README.md) |
| `09` | M3 | [09-eval-verifiers-and-paired-gate.md](./09-eval-verifiers-and-paired-gate.md) | `08` | Sub-step A/B: real temp Git `HostVerificationReceipt`, `evidence_digest` no-diff violation, `BLOCK>INCONCLUSIVE>PENDING_REVIEW>PASS`, **`ANTI-01`** | `done` | 2026-12-07 四方验收及 2 轮返工复核签收通过（0 P0/P1；M3 完成）。基线 `05c00bf`，交付本地清单三态核验、真实临时 Git 仓零改动快照（含 `.gitignore` 源码与 `source_modes` 权限/软链接）、五条确定性防假修复规则与三态审核事务（原子重算门禁、禁外部无审核人豁免、生产任务按产品/项目双隔离）、归档任务断点回扫、S8b 摘要绑定、冻结 MustPass 与全量策略迁移验收、双臂配对去噪、历史重试全量安全扫描、精确整数成本比较、五态回放与 `demo-gate-09` 重置（`reconcile.py` 268 行 + `attempts.py` 162 行）。Codex 独立 `/tmp` 终验 9/9 原反例全闭环（12 场景 + 2 并发检查通过）；`make arch-check` 7/7 契约（187 文件 / 817 依赖）、7/7 架构测试、mypy（**143 文件**）、Ruff 与 ESLint 通过；`make openapi` 逐字节一致、`make web-verify` 通过；`make test` **717 passed, 1 skipped**（可选 iCode 实机烟测；含 9 项返工 93 用例与 `ANTI-01` 14 用例）。留档 P2/E1：被取代必过/迁移历史试次缺单测保守报 `VERDICT_EVIDENCE`、`diagnose_then_handoff_with_cases` 本地 Mock 默认通过（正文留 E1）、读接口持锁同步刷新。[初版验收](../artifacts/acceptance/09/README.md) · [改动清单](../artifacts/acceptance/09/files.txt) · [种子报告](../artifacts/acceptance/09/seed-report.json) · [一轮返工](../artifacts/acceptance/09/rework-1/README.md) · [二轮返工](../artifacts/acceptance/09/rework-2/README.md) · [二轮改动](../artifacts/acceptance/09/rework-2/files.txt) |
| `10` | M4 | [10-workbench-attribution-and-patterns.md](./10-workbench-attribution-and-patterns.md) | `05, 07` | Fingerprint reuse, 15–20 cap + `POST audit-sample/{card_id}`, `mark_released`, soft-merge + cross-domain **`ANTI-03`** | `done` | 2026-12-07 四方验收及 2 轮返工复核签收通过（0 P0/P1；M4 1/3 完成）。基线 `43aa360`，零表结构改动（`enums.md` 新增 `clean_pass_control`），交付工作台 S3–S6（带编号/空格不可抗力剔除、每任务 1 张归因卡与视图聚合 `all_categories[]`、核心上下文模板复用及晚到 Diff / 模板重评失效、未变更低置信度卡保留人工评分、15–20 分层稳定抽检与可选 `expected_analysis_digest` 乐观校验、滚动 4 周去重任务 `≥3` 与乱序/并发归并一致、`MANIFEST_ERROR` 与生产 `confirmed_violation` 优先于合规交接的单次安全模式、`SINGLE_ROUND_CLEAN_PASS` Top 10% 效率聚类、软合并防环与跨域 `ANTI-03` 历史图谱锚点回放、陈旧发布/延迟回执与回滚保护、观察期中间周复发检测、6 个 HTTP 端点与 `overview/weekly` 契约、8 模式 / 363 卡 / 5×20 抽检演示数据及 `demo-reset` 隔离）。Codex 独立 `/tmp` 终验 5/5 项全闭环（12/12 回归 + 18/18 探针，表结构 14/14 零差异）；`make arch-check` 7/7 契约（196 文件 / 922 依赖）、7/7 架构测试、mypy（**152 文件**）、Ruff 与 ESLint 通过；`make openapi` 逐字节一致、`make web-verify` 通过；`make test` **772 passed, 1 skipped**（可选 iCode 实机烟测）。留档 P2：基线占比 0 保持观察、超 4 周晚到 Diff 补跑旧周、单事务持锁调 Agent、`mark_released`/`revert_released` 可选 `db: Session`。[首次交接](../artifacts/acceptance/10/README.md) · [第 1 轮返工](../artifacts/acceptance/10/rework-1/README.md) · [第 2 轮收口](../artifacts/acceptance/10/rework-2/README.md) · [全量日志](../artifacts/acceptance/10/rework-2/test.log) · [专项日志](../artifacts/acceptance/10/rework-2/targeted.log) |
| `10a` | M4 | [10a-test-runtime-optimization.md](./10a-test-runtime-optimization.md) | `10` | `chore/test`: zero-dep speedup (explicit slim seed fixtures, dedicated PG `TEMPLATE` DB, session bare Git template, shared MinIO batch delete, 1:1 node-ID parity vs `32a4c80`) | `done` | 2026-12-08 验收签收通过（零业务代码/零依赖/零表结构改动）。基线 `main@ee7f685`。按用例精简 `BWD_FIXTURES_DIR`（保留 3 组全历史 10 次播种，首次真实 `make seed` 校验精确分布）、专用 `ALLOW_CONNECTIONS false` PG 迁移模板、session 级 KB bare Git 模板与双处 MinIO 批删。全量 `make test` 墙钟 **713.89 → 413.53s（-42.1%）**，Codex `/tmp` 独立复验 `439.62s`（`782 passed, 1 skipped`、**773/773** 基线节点与 **1,529** 显式断言零削弱）；`make db-migrate` 23/4→0/0→23/4。收口微调响应 Codex 2 项清理意见（创建前先登记进 `try/finally` 防 `SIGINT` 漏登、正常退出恢复 `DROP DATABASE IF EXISTS` 保留 `ObjectInUse` 连接泄漏报警），增 3 项自检并通过 `make arch-check`（152 mypy 文件）、`tests/runtime` **13 passed** 与 `tests/db + test_weekly + test_finding_review` **92 passed**（总收集 **786** 节点，含 773 基线 + 13 自检）。[验收报告与收口记录](../artifacts/acceptance/10a/README.md) · [逐例对照](../artifacts/acceptance/10a/node-parity.tsv) · [改动文件](../artifacts/acceptance/10a/files.txt) |
| `11` | M4 | [11-workbench-diff-proposals-and-s8.md](./11-workbench-diff-proposals-and-s8.md) | `09, 10` | S8 clean checkout, `NEEDS_SPEC_REVIEW` vs error, `.DS_Store` immunity, S8b→Gate e2e, idempotent weekly Celery beat | `ready-for-agent` | — |
| `12` | M4 | [12-release-orchestrator-and-live-observation.md](./12-release-orchestrator-and-live-observation.md) | `09, 11` | 4 `release_kind`s (pure-KB finish, rollback lock, emergency diff guard), `pending_operation` + `/resume`, `mark_released`, **`ANTI-04`** | `ready-for-agent` | — |
| `13` | M5 | [13-web-shell-design-system-and-overview.md](./13-web-shell-design-system-and-overview.md) | `05, 10, 12` | 5-menu Shell, shared `GitDiffPanel` (bundled Shiki), `?embed=1`, Menu ① & ⑤, **Playwright screenshots (6)** | `ready-for-agent` | — |
| `14` | M5 | [14-web-kb-explorer-graph-and-wiki-migration.md](./14-web-kb-explorer-graph-and-wiki-migration.md) | `07, 13` | Sub-step A/B: AntV G6 v5 (`node_ref` IDs + type-dispatched drawer + StrictMode safe) + human `/kb/search` + Wiki 3-col, **Playwright screenshots (6)** | `ready-for-agent` | — |
| `15` | M5 | [15-web-workbench-patterns-and-diff-review.md](./15-web-workbench-patterns-and-diff-review.md) | `11, 13` | Pattern library + shared `GitDiffPanel` + audit queue grading, **Playwright screenshots (6)** | `ready-for-agent` | — |
| `16` | M5 | [16-web-eval-and-release-center.md](./16-web-eval-and-release-center.md) | `09, 12, 13` | E2E Submit Batch → Gate → Approve Release + Heatmap + `PENDING_MANUAL_CONFIRM` modal, **Playwright screenshots (6)** | `ready-for-agent` | — |

---

## Enterprise Rollout & Absorption Sign-Off Checklist (After Ticket `16` Local Mock Sign-Off)

Completing Tickets `01`–`16` finishes the full local/mock Phase 1 platform. Before flipping production traffic, record the 3 enterprise rollout checkpoints below:

| Rollout Gate | Target Scope | Mandatory Evidence Before Proceeding | Status |
|---|---|---|---|
| **E1 · Stage 1 Enterprise Shadow Run** | Replace `adapters/enterprise/{ba,code_host,eval_service,corp_wiki,kb_git,s3,auth}` + real `CI-selfhealing` repo & local offline `bge-small-zh-v1.5` ONNX | All Port Contract Tests green against staging; **when enabling live Agent access to BWD, deliver standalone `bwd kb` CLI / MCP client in a dedicated repository (e.g., Go/Rust single binary consuming `contracts/api/openapi.json` & `/api/v1/kb/tools/*`) with verified 3s per-call timeout & fail-stop behavior, and block agent credentials from human-only `POST /api/v1/kb/search` at the SSO/API gateway**; **reconcile `CI-selfhealing` (`6e83e3e` `harness/core.py` JSON `{path, sha256}` without mode) vs BWD `compute_tree_digest` (`path\tmode\tsha256`)**; **structure `selected_disposition` & `policy_banned` as Markdown table rows or sidecar JSON in `CI-selfhealing` reports (replacing prose regex)**; confirm real `icode run` `--task` CLI flag; enable enterprise S3 Bucket Versioning for eval sample input bundles; real 80–150 sample `ds-v1.0` frozen; calibrate gate regression/cost variance thresholds after first baseline; shadow run reconciles trial-by-trial verdicts & container-hours; offline KB benchmark (20–30 real queries) passes; `ANTI-01`–`ANTI-04` green | `pending` |
| **E2 · Stage 2a Gate & Release Cutover** | Enable `PlatformAPort` + BWD orchestration/gate while Existing Eval Service retains single Celery queue & sample/run DB write ownership | Live rehearsal of `standard`, `kb_cold_start`, `kb_emergency_disable`, `PENDING_MANUAL_CONFIRM` recovery, and coordinated rollback; fake-fix hit & miss sampling FP/FN report signed off | `pending` |
| **E3 · Stage 2b Eval Queue & DB Ownership Migration** | Migrate Existing Eval Service Celery queue & sample/run DB tables into BWD PG (upgrade-only migration) | Incremental migration of existing eval rows verified; legacy `{eval_id}` API compatibility & idempotency regression green; rollback-to-legacy-service runbook rehearsed | `pending` |

## Quick Prompts (Copy-Paste Per Ticket Cycle)

### 1. Codex Development Prompt (Single Ticket Only — Hard Stop at `in_review`)

```text
请先阅读 AGENTS.md 与 tasks/STATUS.md，认领当前所有前置依赖均为 done 的最靠前 1 张任务单（本次只做这 1 张，完成后立刻停止，严禁自动开启下一张任务单）。优先阅读该任务单列出的 Context to Read 文档，并按 AGENTS.md 第 1 节指针按需查阅相关契约，严格遵守单向依赖架构红线与一期范围边界。自测全部通过后，请将 tasks/STATUS.md 中该票状态更新为 in_review（不要改为 done），并输出结构化验收交付包：改动文件清单、实跑命令与通过数、关键测试/截图路径及任何已知风险，然后停下等待三方验收。
```

### 2. Independent Reviewer Agent Prompt (Read-Only Per-Ticket Audit)

```text
请对本仓库刚提交待验收的任务单 <填写票号，如 tasks/01> 做一次只读验收审核（不要修改任何代码）。
对照以下材料核查：
1. 本票要求：tasks/<对应文件> 及其中引用的契约（contracts/*、docs/architecture.md、web/DESIGN_SYSTEM.md）
2. 本次实际改动：git status 与 git diff（以及前端票对应的 artifacts/acceptance/ 截图）

请直接给出结论（通过 / 需返工），若需返工仅列出真正违反契约、架构红线、验收条件或存在明显假实现/隐患的问题（按 P0/P1 分级，用大白话写清精确位置、问题场景与最小修法）。
```
