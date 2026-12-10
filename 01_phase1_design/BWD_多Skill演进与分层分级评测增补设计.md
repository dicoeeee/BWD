# BWD 多 Skill 演进、依赖绑定与分层分级评测增补设计（v1.2 · 一期修订）

> **修订基线**：`main@8842538`（工单 `01`–`11` 签收完成后，工单 `12`–`16` 动工前）。
> **修订原则**：保持既有 5 域单向分层与 7 项 `import-linter` / 7 项 `grimp` 契约零放宽；**BWD 知识库（KB，工单 `06`/`07`）不按 Skill 拆分、零改动**；`PlatformAPort` 端口签名零改动；保留冻结的 `0001_phase1_initial.sql`，通过增量迁移 `0002` 升级；`public` 与 `legacy_eval` 保持零跨 Schema 外键。

---

## 1. 业务动机与边界

1. **多 Skill 与依赖绑定**：大型企业无法用单个 Skill 覆盖全部语言、产品、代码仓与入口场景。工作台支持按 **全局 / 产品 / 项目 / 代码仓 × 入口场景（`mr_pipeline` / `local_compile` / `local_log_download` / `version_pipeline`）** 独立演进多种 Skill（例如本地编译、MR 流水线、版本级流水线各自维护独立 Skill，或为特定产品/代码仓维护专属 Skill），由平台记录并解析清晰、唯一的依赖绑定关系。
2. **评测样本分层分级**：允许各产品（乃至项目/代码仓）按授权构筑并迭代自身专属评测样本，同时平台维护公司级通用基准评测样本（`generic`）；不同产品样本互不污染，通用基准与归属产品/项目/仓 P0 共同守住发布底线。
3. **KB 不按 Skill 拆分**：构建排错知识在 MR、本地与版本级流水线高度复用，且 KB 已实现「公共仓 + 产品物理分仓 + 统一复合快照 + `access_scope` 硬隔离 + 检索条件过滤」，所有 Skill 继续共享唯一全局活跃 KB 快照。

---

## 2. 模块落位与数据模型（27 → 29 表：`25 public + 4 legacy_eval`）

### 2.1 分层落位
- **`bwd.kernel.models.skills`**：新增 `Skill`（`public.skills`）与 `SkillBinding`（`public.skill_bindings`）ORM 模型（**严禁**从 `bwd.kernel.__init__` 或 `bwd.apps.cli` 可达路径重导出 ORM）。
- **`bwd.kernel.skills`**：仅放纯数据 DTO、路径/范围校验与纯匹配/解析算法（`resolve_skill_id` 按 `repo > project > product > global` 优先级确定性解析）；需要 SQLAlchemy `Session` 的只读查询放在独立的 `bwd.kernel.skill_queries`（零依赖 `ports`/`domains`/`adapters`）。
- **写操作归属**：Skill 注册、配置更新、归档及绑定管理写接口归属 `domains/workbench` 门面 + `apps/api/skills.py`；`collector`、`evaluation`、`workbench`、`release` 四域各自通过 `bwd.kernel` 无环读取。

### 2.2 新增表与并发不变式
1. **`public.skills`**：
   - 主键与映射：`skill_id TEXT PRIMARY KEY`、`display_name TEXT NOT NULL`、`platform_a_name TEXT NOT NULL UNIQUE`（与 `PlatformAPort.skill_name` 1:1 映射，已归档名称不得复用）。
   - 源码与 S8 配置：`git_repo_id TEXT NOT NULL`、`skill_dir TEXT NOT NULL`、`verified_ref TEXT NOT NULL DEFAULT 'refs/bwd/seed'`、`eval_dir TEXT`（可空）、`sealed_evidence_path TEXT`（可空，与 `eval_dir` 成对校验）、`verified_eval_ref TEXT`、`enterprise_repo_id TEXT`（可空：非空为双层组装，空为独立单仓 Skill）、`verified_enterprise_ref TEXT`、`allowed_skips TEXT[] NOT NULL DEFAULT '{}'`、`runtime_config_json JSONB NOT NULL DEFAULT '{}'::jsonb`。
   - 能力与权限：`supported_entry_scenarios TEXT[] NOT NULL`（纯行级 CHECK 约束：长度 `1..4`、无 `NULL`、全部属于四元枚举 `{'mr_pipeline','local_compile','local_log_download','version_pipeline'}`、且四值计数之和等于数组长度以保证无重复）、`applicable_languages TEXT[] NOT NULL DEFAULT '{}'`、`applicable_build_tools TEXT[] NOT NULL DEFAULT '{}'`、`access_scope TEXT NOT NULL DEFAULT 'internal-public'`（遵循 `internal-public | product:<id> | project:<prod>/<proj>`）、`status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived'))`、`created_at`、`updated_at`。
   - 路径安全：所有 `git_repo_id` / `enterprise_repo_id` 受允许列表约束；`skill_dir` / `eval_dir` / `sealed_evidence_path` 强制规范相对路径、禁止目录越界与符号链接，禁止候选 Diff 自证可信基线或离线套件。
2. **`public.skill_bindings`**：
   - 字段：`binding_id TEXT PRIMARY KEY`、`skill_id TEXT NOT NULL REFERENCES skills(skill_id) ON DELETE RESTRICT`、`entry_scenario TEXT NOT NULL CHECK (...)`、`scope_level TEXT NOT NULL CHECK (scope_level IN ('global','product','project','repo'))`、`product_id TEXT`、`project_id TEXT`、`repo_id TEXT`、`status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive'))`、`created_at`、`updated_at`。
   - 严格四级空值与非空串 CHECK：`global`（三者均 `NULL`）、`product`（`product_id IS NOT NULL AND product_id <> ''` 且另两为 `NULL`）、`project`（`product_id`/`project_id` 非空串且 `repo_id IS NULL`）、`repo`（三者均非空串）。
   - **PG 16 唯一索引**：`CREATE UNIQUE INDEX idx_skill_bindings_unique_active ON skill_bindings (entry_scenario, scope_level, product_id, project_id, repo_id) NULLS NOT DISTINCT WHERE status = 'active';`（杜绝 `NULL` 绕过唯一性）。
   - **串行化事务锁（`SKILL_REGISTRY_LOCK`）**：新增/修改/激活绑定、修改 `skills.access_scope`、缩减 `supported_entry_scenarios`、归档 Skill 全部在同一事务级 advisory 锁内校验不变式：活跃绑定只能指向 `status='active'` 的 Skill、绑定 `entry_scenario` 必须属于该 Skill 的 `supported_entry_scenarios`、且私有 Skill 不得绑定到超出其 `access_scope` 的更宽范围。

### 2.3 存量表增量扩展（`0002_multi_skill_and_tiered_eval.py`）
- 迁移先写入默认 `'ci-self-healing'` Skill 行及**原有 3 个入口**（`mr_pipeline`、`local_compile`、`local_log_download`）的 `global` 活跃绑定（不盲加 `version_pipeline`）。
- 6 张 `public` 表新增 `skill_id`：
  - `healing_tasks`（另增 `skill_resolution_source TEXT NOT NULL CHECK (skill_resolution_source IN ('ba_explicit','binding_resolved','legacy_default'))`、`binding_snapshot_ref TEXT`；**`0002` 迁移将既有 `0001` 老任务显式回填为 `'legacy_default'`**，绝不误标为 `'ba_explicit'`）、`problem_patterns`、`improvement_proposals`、`s8_check_receipts`、`eval_batch_manifests`（另增可空 `selection_policy_json JSONB`）：均为 `skill_id TEXT NOT NULL DEFAULT 'ci-self-healing' REFERENCES skills(skill_id) ON DELETE RESTRICT`；`DEFAULT` 仅服务历史回填，新写路径显式传入 `skill_id`。
  - `releases`：`skill_id TEXT REFERENCES skills(skill_id) ON DELETE RESTRICT`（可空），CHECK 约束 `kb_cold_start`/`kb_emergency_disable` 为 `NULL`、`standard` 非空、`rollback` 锁内校验与被回滚发布一致。
- `legacy_eval.eval_samples`（保持零跨 Schema 外键）：
  - 新增 `sample_tier TEXT NOT NULL DEFAULT 'product' CHECK (sample_tier IN ('generic','product','project','repo'))`、`sample_grade TEXT NOT NULL DEFAULT 'p1_core' CHECK (sample_grade IN ('p0_must_pass','p1_core','p2_extended'))`、`project_id TEXT`、`repo_id TEXT`。
  - 强约束 CHECK：`(sample_grade = 'p0_must_pass') = is_must_pass`；`generic` 强制 `product_id = 'shared' AND project_id IS NULL AND repo_id IS NULL`；`product` 强制 `product_id <> 'shared' AND product_id <> '' AND project_id IS NULL AND repo_id IS NULL`；`project` 强制 `product_id <> 'shared' AND product_id <> '' AND project_id IS NOT NULL AND project_id <> '' AND repo_id IS NULL`；`repo` 强制 `product_id <> 'shared' AND product_id <> '' AND project_id IS NOT NULL AND project_id <> '' AND repo_id IS NOT NULL AND repo_id <> ''`。
  - 历史 `eval_sample_versions.tags_snapshot` 与 `content_sha256` 永不改写；旧版本按读兼容映射缺失字段。

---

## 3. 补充契约一：分层分级选样、独立 P0 基准与防篡改权限

1. **独立基准先算义务、再验 dataset（防小 dataset 逃逸两档 P0）**：
   - BWD 在 `domains/evaluation` 内读取目标 `skill_id` 的配置与活跃绑定，并从评测服务获取当前活跃已批准样本池与冻结 `dataset_version` 的成员维度（`EvalServiceMock` 绝不查询 `public.*`）。
   - **逐入口分层归属与显式 P0 向下继承**：对 `skill.supported_entry_scenarios` 中每个入口 `E`：
     - **Tier 1 通用层（`sample_tier='generic'`）**：`entry_scenario == E` 且满足非空时的 `applicable_languages` / `applicable_build_tools`；其 P0 进入 `required_generic_p0_refs`；执行时该试次仅具备 `internal-public` KB 权限。
     - **Tier 2 专属层（`product`/`project`/`repo`）**：`entry_scenario == E`，且满足以下之一：(a) 按样本自身 `(E, product_id, project_id, repo_id)` 经 `resolve_skill_id` 归属本 `skill_id`（`global` 仅作为兜底解析，不是全公司通配符）；(b) **同入口祖先 P0 继承**：若本 `skill_id` 在入口 `E` 拥有 `project:P/J` 或 `repo:P/J/R` 绑定，则自动继承同一入口 `E` 下的 `product:P`（以及 `repo` 继承 `project:P/J`）的 `p0_must_pass` 样本作为底线（仅限同入口、仅限 P0，P1/P2 由 target 规则决定，绝不跨产品串入）。
   - **提交校验**：v2 标准发布提交时，冻结 `dataset_version` 必须包含活跃样本池中全部适用 `required_generic_p0_refs ∪ required_scoped_p0_refs` 的精确 `(sample_id, sample_version)`，否则返回 **`409` 且 0 试次**。仅供本地隔离演示恢复历史 `demo-gate-09` 的 `scripts/seed_gate.py` 使用独立内部录制恢复入口（不暴露给 HTTP `POST /api/v1/eval/batches`，绝不因请求携带 `gate_rule_version="v1"` 而绕过 v2 防逃逸检查）。
2. **`EvalServicePort` v2 外层围栏（`eligible_refs`）**：
   - `SampleTagQueryRequest` 新增 `eligible_refs: tuple[SampleRef, ...] | None = None` 作为**外层 `AND` 围栏**（`None` 兼容旧 v1 全局语义；`()` 空元组严格返回 0 条，绝不回退全库）。默认 `{}`、用户 `rules`、`recommended_eval_tags`、`cross_scenario`（仅 `len(supported_entry_scenarios) >= 2` 时启用）与 `policy_migrations` 均在围栏内取并集与 `max(repeats)` 去重；越界 `policy_migrations` 返回 `409`。
3. **冻结目标与入选理由（`selection_policy_json`）**：
   - `eval_batch_manifests.selection_policy_json` 冻结 `{policy_version: "v2", skill_id, supported_entry_scenarios, binding_digest, target_refs[], required_generic_p0_refs[], required_scoped_p0_refs[], cross_scenario_refs[], migration_refs[]}`，`frozen_samples` 同步记录每个样本的 `sample_tier`、`sample_grade` 与 `inclusion_reasons[]`（`target | generic_p0 | scoped_p0 | cross_scenario | policy_migration`）。
   - `reconcile.py` 刷新时：`selection_policy_json IS NULL` 仅允许历史 v1 批次；新 v2 标准批次按冻结的 `required_*_p0_refs` 与 `target_refs` 核对遗漏和两档硬门槛（通用 P0 与专属 P0 任一失败即 `BLOCK`，互不抵消；未知/缺字段策略绝不 `PASS`），不因日后改绑重定义历史门禁。
   - `gate.py`：`delivery_reliability` 目标仅适用于含 `mr_pipeline` 的 Skill（纯本地/`version_pipeline` Skill 显式拒绝 `422`/`409`）；`uncovered_slices` 仅评估 `skill.supported_entry_scenarios`，显式区分“不适用”与“有声明入口义务但无有效通过证据”。
4. **写权限与 P0 防退池矩阵**：
   - Skill 注册/修改/归档及所有绑定写操作：一期统一仅限 `is_bwd_reviewer == True`（`403` otherwise）；读接口按 `who.can_read(skill.access_scope)` 过滤（不可见返回 `404`）。
   - `generic` 样本、`verify-repro`、`datasets/freeze`、`runs/cancel`、以及**对任意已有 `p0_must_pass` 样本的任何写操作（无论改状态、范围、预期或内容版本，防止非 reviewer 改内容使其隐式退回 `draft_unverified` 绕过门禁）**：均仅限 `is_bwd_reviewer == True`（`403` otherwise）。
   - 非 reviewer 产品/项目成员可在其 `(allowed_products, allowed_projects)` 范围内创建或迭代非 P0 样本（或新建 `draft_unverified` 新 ID 待 reviewer 复现审核）；`EvalServicePort.upsert_sample` / `patch_sample` 接收由服务端认证层注入的受信写授权上下文（绝不由请求体自报），在样本锁内原子校验**旧属主 + 新属主 + 已有是否 P0**（不靠先 GET 后写，不反向查 `public`；若传 `source_task_id`，由 L4/域在写前经 `collector.facade` 校验源任务可见性）。

---

## 4. 补充契约二：候选身份、离线套件、多入口运行证据与中间态闸门

1. **无套件（`eval_dir IS NULL`）边界（一期从简且零漏洞）**：
   - **`eval_dir IS NULL` 的 Skill 一期仅支持注册与非标准探索试跑（`is_standard_release=False`），暂不支持标准发布**（`POST /workbench/s8b/verify` 或标准发布路径直接返回 `409`），从而保持 `s8_check_receipts.catalog_exit_code NOT NULL` 与完整 S8b 证据链不妥协、绝不伪造 `catalog_exit_code=0`。
   - **`eval_dir IS NOT NULL` 的 Skill**：参数化 `adapters/skill_harness.py` 支持任意配置的 `skill_dir` / `eval_dir` / `sealed_evidence_path`，完整执行 4 步离线套件、生成不可变 Tag 与两份非空摘要（双层 Skill 组装 `bundle`；独立单仓 Skill 的 `generic_skill_sha256` 取 `skill_dir` `packaged=False`，`enterprise_bundle_sha256` 取 `skill_dir` `packaged=True`）；服务端 S8b 回执绑定将 `candidate_repo`、不可变 `candidate_commit`/`candidate_tag`、`package_root`（双层为 `"bundle"`，独立单仓为 `skill.skill_dir`）与摘要一并注入 `skill_download_config`，由评测宿主按该精确坐标取包与核对 `actual_enterprise_bundle_sha256`。
2. **退役手写 Shell 解析器 + 宿主核验后的真实多入口运行证据**：
   - 单入口 MR Skill（`supported_entry_scenarios == ['mr_pipeline']`）合法包含 MR 专属逻辑；
   - 多入口 Skill（`len(supported_entry_scenarios) >= 2`）在 `s8_checks.py` 仅保留轻量静态卫生检查（明确 `MR-only` / `仅适用于 MR` / 无兜底 `CI_MERGE_REQUEST_*`），**删除 145 行手写 POSIX Shell 解析器**；
   - **真实运行时底线（严格采用宿主核验后终判）**：标准发布 Gate 要求目标 Skill 声明的**每一个 `entry_scenario`** 在本批次中均具备 **≥1 条同时满足以下 5 项的试次**：(a) 冻结样本 `entry_scenario == E`；(b) 有效候选臂 attempt（`arm='candidate', is_effective_attempt=True`）；(c) `actual_sample_version == frozen.candidate_sample_version`；(d) `actual_enterprise_bundle_sha256 == manifest.s8b_enterprise_bundle_sha256`；(e) **经宿主证据核验（`attempts.py` 清单/零改动/防假修复）后的最终 `eval_verdict == 'pass'`**（绝不采信核验前的原始服务 `pass`）。`11b` 另保留至少 1 条从最终合并候选 Tag 检出并在无 MR 环境下实际执行本地入口的行为测试。
3. **`11a` → `11b` 消费者闸门**：
   - `11a` 落地时：(a) `apps/s8_gate.py` 立即强制校验 `receipt.skill_id == target_skill_id`（同摘要跨 Skill 冒用返回 `409` 且 0 试次）；(b) 工作台全消费入口（含无参数 Celery 周任务 `workbench.run_weekly_pipeline`、`facts.task_ids`、模板复用、聚类、观察与提案 API）在 `11a` 中显式限定只消费默认 `'ci-self-healing'` 并对非默认 `skill_id` 写入口返回 `409`，直至 `11b` 完成工作台全链路按 `skill_id` 隔离后再放开。

---

## 5. 采集、共享 KB 回滚与 10a 基线保护

1. **采集与 `version_pipeline`**：
   - 首次入库按任务主 `repo_id → project_id → product_id → global` 解析并固化 `healing_tasks.skill_id`（BA 明报优先但须存在于 `skills`；首次晚到任务无已冻结归属时须使用 BA 明报或执行时有效绑定，证据不足/未知显式 ID/无匹配绑定显式报错并阻断该页游标推进，绝不静默归默认，也不把当前路由冒充历史事实）；已入库任务的重放、迟到报告与 T+N 回补永不因改绑重算 `skill_id`；
   - `version_pipeline` 按真实外验回执计算 S2 信号（含 `LOCAL_PASS_OUTER_FAIL@round{k}` 等），无 MR 回补（不造 MR、不标 `NO_FOLLOWUP`）。
2. **共享 KB 与每 Skill 发布/回滚（工单 `12`）**：
   - 保持全局单发布锁 `idx_releases_single_open`；锁内切换前必须校验平台 A `in_flight == False`；严格校验 `(release_kind, skill_id, Skill 包字段, kb_changed)` 自洽（纯 KB 禁止携带 Skill 包变更且绝不调用 `PlatformAPort`）；
   - 纯 KB 回滚按**被撤发布冻结的 KB pre-state** 与最近一次实际改变全局快照的前驱（含 `kb_changed=True` 的 `standard` 发布，而非仅查 `skill_id IS NULL`）核对回退目标；回滚 Skill `S` 时核对被撤发布冻结 pre-state 与 Skill `S` 上一条 `completed` 发布；若全局 KB 已被推进（如 Skill B 推到 `K2`），默认执行 **Skill-only 回滚并保留当前 `K2`**（在缺少兼容确认或请求原子双撤却遇 KB 漂移时，锁前无效请求返回 `409`，锁内发现线上漂移按工单 `12` 原约定持锁转 `PENDING_MANUAL_CONFIRM`）；`rollback_to_version` 无幂等键，`/resume` 对 `pending_operation='rollback'` 须先查 `get_active_version` 再决定完成、条件重试或持锁暂停；
   - 14 天线上观察以**同 `skill_id` 下一次有效发布**截断，期间若发生全局 KB 切换则显式标注混杂事件时间戳。
3. **10a 演示基线保护**：
   - 保留原有 `363 tasks / 409 rounds / 363 MR / 363 cards / 8 patterns / 49 KB / ds-v1.0 (96 samples) / demo-gate-09=PENDING_REVIEW` 单 Skill 基准（支持显式隔离 profile 或独立多 Skill profile），避免破坏 `10a` 全量计数测试；多 Skill 演示通过**替换**本地两条 global 绑定给 `ci-self-healing-local`、新增 `alpha-core-version`（`version_pipeline` + repo 覆盖 product 绑定）及 `ds-v2.0` 分层分级数据集与独立待发布 `PASS` 批次展示完整闭环。
