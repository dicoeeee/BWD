# BWD 知识库与案例库存储与展示设计方案（v0.8 · 一期定稿）

> **核心定位**：为自愈 Agent（经 CLI / MCP）、一线工程人员（经 Web / CLI）与演进工作台/评测服务（经复合快照与 Git Diff 提案流）提供**同一份 AI-Native、结构化、可溯源、具备图谱关联能力的工程知识与案例底座**。
>
> **文档主定义范围**：本文档主定义「Git 多仓文档真源与 PostgreSQL 派生索引/快照图谱还原机制」「远程双工具箱检索协议与统一读取过滤规则（含工程级 `access_scope` 隔离）」「企业 Wiki 批量迁移映射与渐进收敛策略」。数据采集四层模型与门禁规则见 [BWD_评测工程与既有评测服务收编改造方案.md](./BWD_评测工程与既有评测服务收编改造方案.md)（v1.0 · 一期定稿），归因聚类与发布编排见 [BWD_自愈Skill演进工作台设计方案.md](./BWD_自愈Skill演进工作台设计方案.md)（v1.1 · 一期定稿）。
>
> **核心架构选择**：**「Git Markdown 多仓真源（1 公共仓 + N 产品仓）+ PostgreSQL 派生索引与运行态表 + 远程双工具箱（确定性文件原语 `ls / grep / read` + GraphRAG 语义图谱原语 `search / graph`）」**。

---

## 一、架构选型结论

| 核心诉求 | 架构实现方式 | 解决的工程问题 |
|---|---|---|
| **与 Skill 同构、便于 AI 维护** | 真源为带 YAML Frontmatter 的 Markdown 文件，与 `ci-self-healing` Skill 形态一致，演进工作台使用**同一套 Git Diff 审核流**维护 Skill 与知识 | 避免将文档过度拆分进封闭的向量数据库或关系碎表，降低维护成本 |
| **跨产品物理隔离与团队自治** | 采用 **1 个公共仓（`bwd-kb-shared`）+ 每产品 1 个私有仓（`bwd-kb-<product>`）**，复用企业 Git 权限组；强制单向引用（产品仓 → 公共仓） | 解决单一 Git 仓库无法做目录级读权限隔离的问题；各产品团队独立审核发布互不干扰 |
| **快照强一致与完整图谱重放** | 内容解析与向量按 `(blob_sha, indexer_version)` 跨快照复用；仓库归属、文件路径与全局节点标识 `(repo_id, node_id)` 归于快照成员表；关系声明文件 `cross_links.yaml` 同步纳入快照，**边查询同时校验声明文件版本与起止节点**；词表随公共仓提交固定版本 | 彻底解决跨仓同内容/文件改名冲突、删除边但保留节点时历史边残留、跨仓重名节点混淆及词表漂移问题 |
| **确定性探索与图谱语义检索兼得** | 服务端同时提供 **远程只读文件原语（`ls / grep / read`）** 与 **语义图谱原语（`search` 四路粗排 + Cross-Encoder 重排 + 1～2 跳图扩展 + `graph`）**，均不嵌套调用生成式大语言模型；所有工具执行统一读取过滤 | 兼顾精确字面定位的确定性与语义模糊场景的召回率；派生索引可随时按 `(repo_id, commit_sha, indexer_version)` 从 Git 幂等重建 |
| **Web 图谱可视化与私有化部署友好** | PostgreSQL 派生边表直接输出 `{nodes, edges}` 驱动可视化；整体仅依赖企业现有 Git 与 1 套标准 PostgreSQL（加 `pgvector`） | 直观展示资产关联与知识缺口；二期开展重度模块依赖分析时可通过 `GraphRepository` 接口平滑扩展图索引 |

---

## 二、Git 多仓拓扑与文档规范（真源层）

### 2.1 多仓规划（1 公共仓 + N 产品仓）

一期试点先建立 **2 个仓库**（`bwd-kb-shared` + 试点产品仓），后续每接入一个新产品线只需在仓库注册表登记对应产品仓即可：

```text
1. 公共仓：bwd-kb-shared（全公司只读，BWD 团队维护）
   ├── _meta/                          # 受控词表（随 shared_commit_sha 固定版本，防止分类与实体命名发散）
   │   ├── categories.yaml             # 同步自生产环境绑定的企业分类 Profile
   │   ├── tech_entities.yaml          # 技术实体与别名归一表（如 jdk17 / Java 17 → tech:jdk:17）
   │   └── scopes.yaml                 # 四层作用域定义（global / stack_family / product / project）
   ├── INDEX.md                        # 【自动生成】公共层按分类汇总的目录索引
   ├── knowledge/                      # 通用层 + 技术栈族层工程规范 / 错误码 / 排障指南（Playbook）
   ├── cases/                          # 通用及跨产品脱敏晋升的共性处置案例
   ├── pitfalls/                       # 通用失败尝试与反例（独立节点，供多个案例与模式复用）
   └── relations/cross_links.yaml      # 跨条目冲突（CONFLICTS_WITH）与替代（SUPERSEDES）声明

2. 产品仓：bwd-kb-<product>（仅本产品授权可读写，各产品负责人维护）
   ├── INDEX.md                        # 【自动生成】本产品目录索引
   ├── knowledge/                      # 本产品专属规范与规则说明
   ├── cases/                          # 本产品及下属工程的五段式实战案例（按企业分类分目录）
   ├── pitfalls/                       # 本产品专属失败尝试与反例
   └── relations/cross_links.yaml      # 本产品内部的冲突与替代声明
```

**两条跨仓引用约束**：
1. **强制单向引用**：产品仓允许引用公共仓的 `shared:KNW-*`、`shared:PIT-*`、`_meta/` 受控词表与公共 `PAT-*`；**公共仓不得引用任何产品仓，产品仓之间不得互相引用**。
2. **跨产品复用通过“脱敏晋升”实现**：当演进工作台发现某产品仓中的案例具有跨产品共性价值时，生成脱敏晋升 PR 合入 `bwd-kb-shared`，不建立跨产品仓的直接引用。

*注*：Web 端维护人员在线编辑保存时，由后端自动写入对应 Git 仓库的候选分支，用户无需直接使用 Git 命令行。

### 2.2 三类 Markdown 文件标准格式

所有资产统一由 **YAML Frontmatter（机器过滤字段与显式图谱边声明）** 与 **Markdown 正文（人工阅读与 Agent 读取同源）** 构成：

#### 1. 处置案例（`cases/<category>/CASE-0042.md`）
```markdown
---
id: CASE-0042                              # 仓内唯一；全局标识为 (repo_id, id)，对外表示为 shared:CASE-0042
type: case
title: Maven 私有镜像 mirrorOf 拦截导致内部快照包解析失败
summary: Maven 3.8+ 默认拦截 HTTP 仓库且 mirrorOf=* 劫持私仓，需在 settings.xml 排除内部仓库 ID。
category: build/dependency-resolution      # 对应 _meta/categories.yaml
scope: { level: stack_family, ref: java-maven }
status: published                          # draft | published | needs_review | deprecated
ai_access: true
access_scope: internal-public              # 或指定 product / project 访问范围
error_fingerprints:                        # 归一化报错模板（支撑报错指纹精准召回）
  - "Could not find artifact * in * blocked mirror"
  - "blocked mirror for repositories"
tech_entities:                             # 显式边 INVOLVES_TECH
  - { id: "tech:maven:3.8+", role: "env" }
  - { id: "tech:file:settings.xml", role: "fix" }
pattern_id: PAT-012                        # 显式边 INSTANCE_OF（关联演进工作台问题模式）
related_playbooks: [shared:KNW-0007]       # 显式边 GUIDED_BY
pitfalls: [shared:PIT-0019, PIT-0023]      # 显式边 HAS_PITFALL
derived_from: { type: wiki, page_id: "12345", revision: "r18", ref: "https://wiki.corp/pages/12345" }
evidence_refs: ["task:9921", "mr:order-svc!418"]
source_lineage_id: "lin_a82f9c"            # 与评测集关联，用于按配对试次区分回放与泛化
owner: bwd-team
updated_at: 2026-12-01
---
## 现象与报错
## 适用条件（含已知不适用边界）
## 根因机制
## 有效处置动作
## 验证方法与通过标准
```

#### 2. 工程知识（`knowledge/<category>/KNW-0007.md`）
Frontmatter 结构同上，设置 `type: knowledge`、`subtype: playbook | spec | error_code | rule_note`，允许在无具体案例支撑时独立存在，正文按规范说明或标准排障步骤组织。

#### 3. 失败尝试与反例（`pitfalls/PIT-0019.md`）
将已证实无效的失败尝试和被拦截的投机修复抽离为独立节点，供多个案例和问题模式复用。Frontmatter 设置 `type: pitfall`、`severity: failed_attempt | fake_fix_ban`、`error_fingerprints`、`tech_entities` 与 `evidence_refs`；正文包含三段：**错误做法 / 无效原因或违规说明 / 正确替代方向**。

---

## 三、逻辑图谱本体（7 类节点 + 8 类封闭强语义边）

```mermaid
flowchart LR
  CAT["Category<br/>企业分类小类"]
  PAT["ProblemPattern<br/>问题模式（锚点终点）"]
  KNW["Knowledge<br/>工程知识 / Playbook"]
  CAS["Case<br/>处置案例"]
  PIT["Pitfall<br/>失败尝试与反例"]
  TEC["TechEntity<br/>受控技术实体"]
  SCP["ScopeNode<br/>四层作用域"]

  CAS -->|"INSTANCE_OF"| PAT
  CAS -->|"BELONGS_TO_CATEGORY"| CAT
  KNW -->|"BELONGS_TO_CATEGORY"| CAT
  CAS -->|"GUIDED_BY"| KNW
  CAS -->|"HAS_PITFALL"| PIT
  CAS -->|"INVOLVES_TECH（版本条件）"| TEC
  KNW -->|"INVOLVES_TECH"| TEC
  CAS -->|"SCOPED_TO"| SCP
  KNW -->|"SCOPED_TO"| SCP
  CAS -.->|"CONFLICTS_WITH / SUPERSEDES"| CAS
```

- **版本化内容节点（3 类，存储于 Git Markdown）**：`Knowledge`、`Case`、`Pitfall`。全局唯一标识为 `(repo_id, node_id)`（对外简写为 `<repo_alias>:<node_id>`），彻底避免公共仓与产品仓出现同名编号时取错对象。
- **受控锚点节点（4 类）**：
  - `Category`、`TechEntity`、`ScopeNode`：来自公共仓 `_meta/`，**随 `shared_commit_sha` 固定版本**；
  - `ProblemPattern`：引用演进工作台的问题模式表，合并时强制执行**软合并（保留旧 `pattern_id` 记录并记录 `merged_into_pattern_id` 映射，不物理删除旧 ID）**。**一期仅作为 `Case --INSTANCE_OF--> ProblemPattern` 的锚点终点**（图扩展经 `INSTANCE_OF` 反向查找同模式兄弟案例，不存储工作台动态编辑的 `PAT → Playbook` 边）；查询任意历史快照图谱时，严格按该快照内案例原始声明的 `pattern_id` 遍历，**不跟随事后的 `merged_into_pattern_id` 合并指针**，确保拓扑完全可复现。*【一期范围边界】*：Web 回看历史快照时，动态模式的展示标题默认读取最新名称；**一期不对动态模式展示属性建设历史版本快照，也不对语义重排模型或排序配置做快照版本化锁定以追求检索 Top-K 100% 确定性重放**（二期按需扩展）。
- **封闭 8 类有向边**：`INSTANCE_OF`、`HAS_PITFALL`、`GUIDED_BY`、`INVOLVES_TECH`、`BELONGS_TO_CATEGORY`、`SCOPED_TO`、`CONFLICTS_WITH`、`SUPERSEDES`（`derived_from` 一期作为 Frontmatter 溯源元数据留存，不生成指向外部 Wiki/MR 的图边）。一期禁止大模型自动抽取开放自由三元组，保证图谱语义与存储校验严格闭合。

---

## 四、PostgreSQL 派生索引与运行态表（共 8 张物理表）

单个 PostgreSQL 实例划分为两部分：**前 5 张为 Git 派生索引表**（按 `(repo_id, commit_sha, indexer_version)` 幂等构建，损坏或升级解析器/向量模型时可随时从 Git 全量重建），**后 3 张为高频运行态表**（仅存数据库，不写入 Git）。

### 4.1 派生索引如何保证任意历史快照的图谱 100% 准确还原？

在基于文件内容哈希（`blob_sha`）复用索引时，容易出现三类隐蔽缺陷：① 同一文件复制到公共仓或改名后，若把 `repo_id` 和 `file_path` 写在内容表里会主键冲突；② 新版 `relations/cross_links.yaml` 删除了案例 A 与案例 B 之间的冲突边，但 A 和 B 两个文件本身未修改——如果查边时只检查“起点 A 和终点 B 都在当前快照中”，被删除的旧边仍会残留出现；③ 公共仓 `_meta/` 词表更新后，历史快照的分类和实体映射可能漂移。

**本方案通过「内容与归属解耦 + 声明文件入快照 + 查边三项关联校验」彻底根治上述问题**：
1. **内容表（`kb_blobs`）只存文件内容、摘要与向量**，不存仓库名、路径和节点 ID；
2. **快照成员表（`kb_snapshot_blobs`）**完整记录该快照包含的每一份 Markdown 文件以及 **`relations/cross_links.yaml`** 的 `(repo_id, file_path, node_id, blob_sha)`；
3. **查询任意图谱边时，同时满足三项校验条件**：① 声明该边的源文件 `blob_sha`（Markdown 文件或 `cross_links.yaml`）存在于当前 `snapshot_id` 的成员表中**且该声明文件自身同样通过读取与 `access_scope` 权限过滤**（防私有 `cross_links.yaml` 泄露跨公开节点的关系）；② 起点 `(src_repo_id, src_node_id)` 存在于当前快照且通过读取过滤；③ 终点按类型校验：文档节点存在于当前快照且通过过滤，词表锚点按 `shared_commit_sha` 校验，`ProblemPattern` 锚点严格按快照内原始 `pattern_id` 保留。

#### 表 4-1：5 张派生索引表结构

| 序号与表名 | 主键与核心字段 | 设计说明 |
|---|---|---|
| **1. `kb_blobs`**<br>*纯内容索引表* | **PK：`(blob_sha, indexer_version)`**；`node_type`、`title`、`summary`、`rendered_markdown`、`frontmatter_json`、`category_code`、`scope_level`、`scope_ref`、`status`、`ai_access`、`access_scope`、`error_fingerprints[]`、`fingerprint_text`、`fts_tsv`、`summary_embedding` | 不存储 `repo_id`、`file_path` 与 `node_id`。同一内容跨仓复用或改名时共享解析结果与向量；升级向量模型或解析器时递增 `indexer_version` 平滑重建 |
| **2. `kb_blob_edges`**<br>*声明级边索引表* | **PK：`(blob_sha, indexer_version, edge_seq)`**；`src_ref`、`dst_ref`（支持 `shared:` 跨仓前缀）、`dst_node_type`、`edge_type`、`properties`、`weight` | 存储单份声明文件（Markdown Frontmatter 或 `cross_links.yaml`）解析出的原始边；查询时必须经过上述三项关联校验 |
| **3. `kb_snapshots`**<br>*复合快照主表* | `snapshot_id (PK)`、`repo_commits (JSONB)`（记录各仓 `commit_sha` 与 `indexer_version`）、`shared_commit_sha`、`snapshot_type (candidate\|released\|archived)`、`parent_snapshot_id`、`linked_release_id`、`build_status (building\|ready\|failed)`、`is_active_release`、`created_at` | 仅当全部成员仓幂等构建完毕且通过完整性校验后，`build_status` 置为 `ready` 允许参与评测或发布；切换生效与回滚仅更新 `is_active_release` |
| **4. `kb_snapshot_blobs`**<br>*快照成员映射表* | **PK：`(snapshot_id, repo_id, file_path)`**（并建唯一索引 `(snapshot_id, repo_id, node_id)`，其中 `cross_links.yaml` 的 `node_id` 记为 `META:cross_links`）；`blob_sha`、`indexer_version`、`node_type`、`status`、`ai_access`、`access_scope` | 唯一承载某快照时刻的仓库归属、文件路径、全局节点标识 `(repo_id, node_id)` 及权限/状态冗余字段（加速统一读取过滤与主快照 `grep`） |
| **5. `kb_vocab_snapshots`**<br>*版本化受控词表* | **PK：`(shared_commit_sha, node_id)`**；`node_type (category\|tech_entity\|scope)`、`name`、`aliases[]`、`parent_id`、`meta` | 按 `bwd-kb-shared` 提交号固定版本；重放任意历史快照时读取当时词表 |

**索引构建与过滤必验场景（6 项）**：① 同 `blob_sha` 文件跨公共仓与产品仓复用；② 文件改名与删除；③ `cross_links.yaml` 删除冲突边但保留两端案例节点后，新旧快照图边各自准确；④ 公共仓与产品仓存在同编号节点时不取错对象；⑤ 两个产品仓并发提交生成快照及模式软合并后，重放历史快照图谱拓扑完全一致；⑥ 请求入参伪造其他工程 `project` 时被 `access_scope` 严格拦截，无法越权读取其他工程私有条目。

### 4.2 高频运行态表（3 张表，仅存 PostgreSQL）

| 序号与表名 | 核心字段 | 业务作用 |
|---|---|---|
| **6. `kb_usage_logs`** | `log_id`、`run_id`、`snapshot_id`、`product_id`、`action (ls\|grep\|read\|search\|graph)`、`query_text`、`filters`、`seed_node_ids[]`、`expanded_node_ids[]`、`returned_case_ids[]`、`read_node_ids[]`、`latency_ms`、`created_at` | 将「目录浏览」「返回案例条目」「读取完整原文」分开记账，支撑检索调试、预算核算与效果归因 |
| **7. `kb_node_stats`** | **PK：`(repo_id, node_id)`**；`hit_30d`、`read_30d`、`fail_after_read_30d`、`stale_alert`、`last_hit_at` | 定时统计热度，驱动自动老化告警（频繁被读但任务仍持续失败的条目触发待复核） |
| **8. `kb_wiki_migrations`** | `migration_id`、`wiki_page_id`、`wiki_revision`、`source_url`、`source_anchor`、`target_repo_id`、`target_node_id`、`last_applied_commit`、`last_applied_blob_sha`、`draft_markdown`、`extracted_edges`、`confidence`、`review_status (pending\|approved\|conflict\|rejected)`、`target_branch`、`updated_at` | 维护企业 Wiki 页面修订号与目标 BWD 条目的持久映射；**再次导入时比对目标仓当前文件的 `blob_sha` 与 `last_applied_blob_sha`，若不一致说明该条目已被人工编辑，自动标记 `conflict` 进入三栏审校，防止覆盖人工成果** |

---

## 五、运行时检索管线与 CLI / MCP 双工具箱

**运行原则**：Git 仓库仅托管在 BWD 服务端，自愈 Agent 运行时不克隆仓库，而是通过 MCP 或 CLI 调用 BWD 服务端接口。服务端暴露两类检索原语（均不嵌套调用生成式大语言模型），并严格遵守 `ci-self-healing` 的检索预算与统一过滤规则：

```mermaid
flowchart LR
  AG["自愈 Agent<br/>按处置分支决定是否检索"] -->|"精确报错词 / 目录浏览<br/>bwd kb grep / ls"| FS["远程只读文件原语<br/>五项统一过滤：snapshot_id + 允许仓 + access_scope<br/>+ ai_access=true + status IN (published, needs_review)"]
  AG -->|"语义模糊 / 跨工程 / 图谱召回<br/>bwd kb search"| F["① 五项统一读取过滤<br/>BWD_SNAPSHOT_ID + 允许仓 + access_scope<br/>+ ai_access=true + status IN (published, needs_review)"]
  F --> S1["② 四路并行粗排（Top 20~30）<br/>路① 报错指纹 · 路② BM25/符号<br/>路③ 分类与实体 · 路④ pgvector 摘要向量"]
  S1 --> RR["③ Cross-Encoder 重排<br/>小模型精排（Top 30 → Top 5）"]
  RR --> S2["④ 1～2 跳图谱扩展（三项关联校验）<br/>HAS_PITFALL 失败反例 · INSTANCE_OF 兄弟案例差异<br/>GUIDED_BY 排障指南 · CONFLICTS / SUPERSEDES 预警"]
  FS -->|"返回精确路径与命中行（≤20条）"| AG
  S2 -->|"返回精简摘要卡（区分 case 与 knowledge）"| AG
  AG -->|"按需挑选 1~3 篇调 bwd kb read 读原文"| GET["按 (repo_id, node_id) 返回完整 Markdown<br/>+ 同过滤条件内联 1 跳反例 + read_at"]
```

### 5.1 CLI / MCP 双工具箱（对齐 [case-retrieval.md](file:///Users/zhujiayi/personal/01_program/03_github/CI-selfhealing/skills/ci-self-healing/references/case-retrieval.md)）

| 工具类别 | 命令 / MCP 工具 | 定位与实测延迟目标 | 关键入参 | 返回规范与限流约定 |
|---|---|---|---|---|
| **确定性文件原语** | **`bwd kb ls`** / `kb_ls` | 列出目录或分类索引，目标 `< 10ms` | `dir?`、`product`、`snapshot_id?` | 仅列出通过 5.3 节统一过滤的条目（默认 1 层附标题与一句话摘要）；**记为目录浏览，不计入案例命中** |
| | **`bwd kb grep`** / `kb_grep` | 确定性字面 / 正则检索；目标：主快照 `rg` `< 15ms`，历史/评测快照 PG `< 50ms` | `pattern`、`dir?`、`product`、`snapshot_id?`、`limit(默认 20)` | 强制执行 5.3 节五项统一过滤；返回全局 `node_ref (<repo>:<id>)`、`file_path`、`node_type`、`title`、命中行及前后各 1 行上下文（**不返回整篇文档正文**）；**单次响应截断 ≤ 1,500 Tokens** |
| | **`bwd kb read`** / `kb_read`（兼容别名 `get`） | 按全局 `node_ref` 或 `file_path` 读取完整正文，目标 `< 15ms` | `ref_or_path`、`product`、`snapshot_id?`、`offset?`、`max_chars?` | 强制执行 5.3 节过滤（`draft` 或 `deprecated` 返回已停用/不可读）；返回 `case_source_id("bwd-kb")`、`node_ref`、`node_type`、`snapshot_id`、`version(blob_sha)`、`source_url`、**`read_at`（ISO8601 时间戳）**及 `rendered_markdown`（文末自动内联经同一过滤条件校验的 1 跳失败反例与冲突提示） |
| **语义与图谱原语** | **`bwd kb search`** / `kb_search` | 四路粗排 + Cross-Encoder 重排 + 1～2 跳图扩展，目标 `150～300ms` | `query`、`category?`、`product`、`project?`、`tech?`、`node_type?`、`limit(默认 5)`、`snapshot_id?` | 返回 Top K 精简摘要卡，显式区分 `node_type (case\|knowledge\|pitfall)`、`node_ref`、`snapshot_id`、`version`、`title`、`summary`、`scope`、`match_reason`、`applicability_hint`、`pitfall_count`、`related_playbooks[]`、`conflict_warnings[]`、`source_url` |
| | **`bwd kb graph`** / `kb_neighbors` | 查看节点 1～2 跳关系图，目标 `< 30ms` | `node_ref`、`product`、`hops(1\|2)`、`edge_types?`、`snapshot_id?` | 经边三项校验与 5.3 节过滤，返回精简 `{nodes, edges}` JSON 或树状视图；**不计入案例命中** |

*注*：上述响应时间为设计压测目标，一期上线前依据企业实际硬件与数据量级经实测验证确定。

### 5.2 检索边界与预算控制（严格遵循 Skill 规范）
1. **遵从处置分支与共享上限**：仅按 `SKILL.md` 处置方式表触发检索（`diagnose_then_handoff` 全程跳过案例访问）；有限交接检索与分类直查严格遵循 `case-retrieval.md` 上限——**BWD 与企业 Wiki 共享单个失败对象累计最多 3 次搜索（`grep` 与 `search` 含翻页请求均计入搜索次数）、读取至多 3 篇候选原文、总检索时间预算 ≤ 60 秒**。`grep` 仅返回命中行及前后各 1 行上下文，不计入原文读取配额；但若任何搜索调用返回大段文档正文内容，须同步计入「至多 3 篇候选原文」上限，严禁借 `grep` 或翻页变相绕过原文阅读预算。
2. **命中口径分账**：`kb_usage_logs` 与接口返回严格区分四类动作——**目录浏览（`ls`/`graph`）、返回案例条目（仅 `node_type = case` 计作案例命中，纯知识或图谱节点不混计）、读取完整原文（`read`）、确认适用**。
3. **异常停止与防阻塞**：单次调用设置 3 秒超时；遇到权限拒绝、超时或服务异常时，遵循 `case-retrieval.md` 立即停止本次有限检索、保留已取得材料并如实记录访问缺口。
4. **连接形态**：优先采用 **MCP 长连接**（或单二进制 CLI），避免脚本冷启动延迟。

### 5.3 统一读取过滤规则与任务级快照透传（主定义）
- **五项强制过滤条件（全部 5 个工具、`read` 内联反例、图谱节点/边查询、主快照 `grep` 及所有服务端缓存键统一执行）**：
  1. `snapshot_id` 锁定；
  2. `repo_id IN ('bwd-kb-shared', 'bwd-kb-<trusted_product>')`；
  3. **`access_scope` 工程级访问边界校验**：调用方所属产品与工程身份必须由企业认证令牌、Git 权限组或调度任务上下文可信注入，校验条目 `access_scope`（`internal-public` / 指定 `product` / 指定 `project`）在调用方授权范围内；**请求入参中的 `product / project` 仅允许收窄查询范围，严禁越权扩大访问其他工程私有条目**；
  4. `ai_access = true`；
  5. **`status IN ('published', 'needs_review')`**（**严格排除 `draft` 与 `deprecated`**，确保紧急停用条目发布修订快照后立即从所有工具、图谱边与内联输出中不可见）。
- **`snapshot_id` 优先级与任务内透传**：
  - 优先级：接口显式参数 > 环境变量 `BWD_SNAPSHOT_ID` > 当前 `is_active_release = true` 线上复合快照；
  - 每次响应均回传实际生效的 `snapshot_id`；生产调度器在任务启动（或首次查 BWD 获取 `snapshot_id` 后）经 `BWD_SNAPSHOT_ID` 透传至该任务后续全部轮次与查询；
  - **向后兼容约束**：每次知识快照升级保持对相邻一版 Skill 向后兼容。

---

## 六、Web 可视化展示与管理界面（合入 BWD 统一平台）

**前端形态（已确认）**：合入 **BWD 统一 Web 平台**（代码按路由模块化，预留 `?embed=1` 无侧边栏嵌入模式），全平台统一收敛为 **5 个一级菜单**：
`① 总览与周报 ｜ ② 知识与案例库 ｜ ③ Skill 演进工作台 ｜ ④ 评测与发布中心 ｜ ⑤ 任务与证据审计`

1. **知识与案例检索页**：支持自然语言与报错直查、多维筛选（仓库/产品、类型、四层作用域、企业分类、状态、来源），列表呈现作用域、适用条件摘要、关联失败反例数、版本号与近 30 天命中数；v1.1 补充「模拟 Agent 检索调试器」与「面向人的 AI 综合问答开关」。
2. **关系图谱探索器（避免节点密集难以阅读）**：
   - **局部子图探索（v1.0 核心交付）**：嵌入详情页或独立展开，默认以中心节点展示 **1～2 跳（5～30 节点）**，颜色区分节点类型、虚线框区分公共仓与产品仓；**支持点击边查看关系属性与声明文件、双击展开下一跳、右侧抽屉直接下钻对应条目原文**；
   - **领域知识全景图（v1.1 扩展）**：按企业分类或产品切片的层次布局（`分类 → 问题模式 → Playbook / 案例 / 反例`），高亮高频缺案例模式、未解决冲突边与自动老化告警节点。
3. **条目详情页（人机同源 + 无感 Git 治理）**：支持「结构化卡片视图（五段结构 + 高亮失败尝试反例区 + 1 跳迷你图）」与「Agent 原文 Markdown 视图」一键切换；在线编辑自动提交至对应 Git 仓候选分支，支持任意两版 `git diff` 对比、跨产品脱敏晋升至公共仓、紧急标记 `deprecated` 或 `ai_access: false` 发布修订快照。
4. **Wiki 批量迁移与演进草稿审校台**：
   - **冷启动批量迁移**：支持按产品分批、按 Wiki 空间/目录树/URL 清单批量拉取并剔除无工程内容页面；在 `kb_wiki_migrations` 建立映射并保存 `last_applied_blob_sha`（再次导入发现人工编辑冲突自动转三栏审校）；大模型结构化转换时重点核验表格与代码块中的适用条件不丢失，不将未验证经验误写为已验证修法；高置信且通过 CI 校验条目支持批量确认，低置信/冲突/证据不足条目进三栏审校或退审；**每个产品批次上线前须执行业务质量抽检并设置明确抽检退回阈值**（核验根因、适用边界、验证依据与原文链接，抽检合格率低于阈值时整批打回调整转换提示词与模板，确保达标后再合入上线）；
   - **日常演进草稿池**：集中承接演进工作台每周提炼的实战成功案例、失败反例、跨产品脱敏晋升 PR 及生产兜底高频命中的长尾 Wiki 迁移提案。
5. **复合快照与发布中心（位于「④ 评测与发布中心」）**：展示当前线上 `released` 复合快照、候选 `candidate` 快照、各仓 `commit_sha`、关联 `release_id` 及跨仓 Git Diff / 图谱变更清单，支持发布与秒级回滚。

---

## 七、与 Agent Memory、工程训练语料的边界

- **短期工作记忆**：外层 MR 调度器可选将第 1 轮结论与外层验证失败点透传给第 2 轮 Agent（一期独立接入，字段缺失不阻塞数据采集）；
- **局部长期 Memory**：一期不另建通用 Memory 平台，二三期按需引入并经晋升通道提纯入 BWD 知识库（运行时优先级：当前现场实时证据与企业硬策略 > BWD 知识库 > 局部 Memory）；
- **工程训练语料（物理分离，不入 Git）**：原始日志、多轮轨迹与人工 MR Diff 由公共采集模块归档至 S3；三期萃取训练语料（SFT / DPO / 纠错对）时按 `lineage_id` 隔离评测样本家族，投机假修复严禁进入正面 SFT，知识停用按血缘标记 `TAINTED`。

---

## 八、图谱质量治理、业务验收与实施计划

### 8.1 图谱准入校验（Git 候选分支自动 CI 检查，仅含提交期静态校验）
1. **受控词表与单向引用强校验**：`category`、`tech_entities`、`scope` 必须命中对应 `shared_commit_sha` 的 `_meta/` 词表；引用的 `pitfalls`、`related_playbooks` 必须满足单向引用且目标存在；`access_scope` 取值必须合法。
2. **边类型封闭**：一期仅允许 8 类强语义边（`derived_from` 仅作 Frontmatter 元数据），拒绝开放自由三元组。
3. **脱敏与安全准入校验**：严禁在知识或案例正文中写入明文凭据、密钥与内部 Token；晋升合入公共仓 `bwd-kb-shared` 的条目须通过脱敏规则扫描，确保不含特定产品私有信息。

### 8.2 检索与图扩展业务质量验收
- 上线前选取 **20～30 条人工核实的真实报错查询**，离线对比「基础检索」与「叠加 1～2 跳图扩展 + Cross-Encoder 重排」后的 **Top-K 适用案例召回率、错误关联率与实测 P95 延迟**，以实测数据验证各检索组件增益。

### 8.3 分阶段实施与已确认运营策略
- **v1.0（约 3～4 周，维持完整检索范围）**：公共仓与试点产品仓初始化、Frontmatter 提交期 CI 校验器、按 `(repo_id, commit_sha, indexer_version)` 幂等构建的 Git Indexer 与 PG 8 张物理表（通过 6 项索引构建与权限过滤验收）、远程双工具箱（`ls/grep/read` + 四路粗排 + Cross-Encoder 重排 + 1～2 跳图扩展 + `graph` + 五项统一过滤）、Web 检索页/详情页（含局部关系图下钻）/Wiki 批量迁移审校台/复合快照页。
- **v1.1（约 2 周，运行期治理与展示增强）**：领域知识全景图、模拟 Agent 检索调试器、面向人的 AI 综合问答、可选离线包、与演进工作台双向实战草稿联动、**运行期自动老化巡检告警**（基于 `kb_usage_logs` 与 `kb_node_stats`，近 4 周被读全 ≥ 5 次但对应任务持续失败或疑似人工修正的条目自动标 `stale_alert`）。

| 运营议题 | 已确认方案 | 实施细则 |
|---|---|---|
| **与企业 Wiki 的过渡终态** | **主从双源 → 渐进收敛** | ① 过渡期主从双源**共享 3 次搜索 / 3 篇原文上限**：优先查 `bwd-kb`，未命中且有余量时兜底查企业 Wiki；<br>② 兜底高频命中的长尾 Wiki 自动推入迁移审校台结构化迁移导入；<br>③ **停用 Wiki 条件**：须同时满足 **BWD 有效召回率达标 + Wiki 兜底有效补缺率持续低位 + 产品负责人确认**，方可按产品逐步停用 Wiki |
| **发布与紧急停用节奏** | **冷启动批量迁移 + 日常随演进平台补充 + 紧急停用通道** | ① 启动期批量迁移 Wiki（经业务抽检、Git CI 与索引完整性校验）直接发布冷启动基线复合快照；<br>② 日常期随演进工作台每周例行发布以统一 `release_id` 过评测门禁发布；<br>③ **紧急停用路径**：将问题条目标为 `deprecated` 或 `ai_access: false` → 过 Git CI 与 30 秒检索冒烟检查（确认目标条目从全部 5 个工具结果中消失）→ 发布修订复合快照并登记新 `release_id` 审计记录与回滚点 |
| **前端形态** | **合入 BWD 统一 Web 平台** | 与演进工作台、评测中心并列为 5 个一级菜单，路由模块化并预留 `?embed=1` 嵌入模式 |
