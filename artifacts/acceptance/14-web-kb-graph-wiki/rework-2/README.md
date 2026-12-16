# 工单 14 · 第 2 轮返工复验

2026-12-15 · `main@b01f6ef` 上工单 14 的未提交工作区 · `in_review`。本轮只修复共享仓条目紧急停用入口，并统一浏览器验收口径。[工单](../../../../tasks/14-web-kb-explorer-graph-and-wiki-migration.md) · [状态板](../../../../tasks/STATUS.md) · [本轮文件](files.txt)

## 停用入口与 Agent 视角

在隔离的 Git 种子副本中，`bwd-kb-shared:PIT-0005` 保留 `published`、`ai_access=true`，仅把 `access_scope` 改为 `product:alpha`。仓库原始样本未动。多产品审核员的仅公共仓预览为空，Alpha 实际 Agent 读取为 HTTP 200。旧实现把默认预览文本当作可操作资格，审核员在三个视图均看不到按钮，普通 Alpha 读者却能看到。

[条目详情](../../../../backend/src/bwd/domains/kb/_internal/items.py) 增加只读字段 `can_prepare_emergency_disable`。条目必须通过可信读取范围校验，属于当前线上快照，允许 AI 访问，状态为 `published` 或 `needs_review`。操作人还需满足[复合快照构建](../../../../backend/src/bwd/domains/kb/facade.py)的审核员及全部注册仓库访问条件。[页面](../../../../web/src/features/kb/Governance.tsx)同时核对当前快照仍在线。选择产品继续收窄读取，既有编辑、构建和发布校验不变。

| 场景 | 修复前 | 修复后 |
|---|---|---|
| 审核员打开线上反例 | 结构化卡片、仅公共仓和 Alpha 各 0 个入口 | 三个视图各 1 个入口。从页面将反例设为已弃用、构建候选快照，再由测试客户端调用发布接口，HTTP 200，线上指针切换成功 |
| Alpha 普通读者 | 可读原文，错误显示入口 | 仍可读原文，停用入口为 0 个 |
| 其他边界 | 预览内容无法表达操作资格 | 非线上快照、仅部分仓库可用的审核员、草稿、已弃用和 AI 关闭均无资格。需要复核且 AI 可读的条目允许准备停用。Beta 无读取权限时详情返回 404 |

[仅公共仓 · 修复前](before-public.png) · [仅公共仓 · 修复后](after-public.png) · [后端测试](../../../../backend/tests/kb/test_web.py) · [Playwright 回归](../../../../web/e2e/14-web-kb-rework.spec.ts)

## 验收记录

| 检查 | 结果 |
|---|---|
| [先补失败测试](red.log) | `make test PYTEST_ARGS='tests/kb/test_web.py::test_emergency_disable_eligibility_is_independent_of_preview --tb=short'` 缺少资格字段。`make web-e2e` 两条新增回归按预期失败，原有 37 项通过 |
| [后端专项](targeted.log) | `make test PYTEST_ARGS='tests/kb/test_web.py tests/kb/test_http.py tests/kb/test_snapshots.py tests/kb/test_lifecycle_search.py tests/kb/test_wiki_migrations.py tests/contracts/test_kb_git.py tests/release/test_kb_release.py tests/ticket11c/test_graph.py tests/integration/test_anti_03.py tests/workbench/test_anti_03_replay.py -rs --tb=short'` 通过 50 项 |
| [生成契约](openapi.log) | `make openapi` 两次，OpenAPI 和 TypeScript 各自 SHA-256 一致。[API 语义](../../../../contracts/api.md)与生成类型已同步。[DDL、ORM、Alembic 零差异](schema-zero-diff.log) |
| [架构](arch-check.log) | `make arch-check` 通过，7/7 契约、7/7 架构测试、Ruff、严格 mypy 219 文件及 ESLint 均通过。G6 唯一导入点为 `KnowledgeGraph.tsx` |
| [后端全量](affected.log) | `make test-affected` 触发全量回退，6 个 worker 在 467.72 秒内执行 1,355 个节点，1,354 passed、1 skipped、0 条 pytest 告警。[逐 worker 核对](parallel-summary.log) · [节点与结果](nodes.tsv) |
| [Web](web-verify.log) | `make web-verify` 类型检查、生产构建和 39 项 Playwright 验收通过，其中工单 14 有 15 项。91 次控件检查零违规。临时库和桶均已清理 |
| [复验场景对照](cross-check.log) | `make test PYTEST_ARGS='../.local_runtime/t14-r2/review/test_round1.py -s --tb=short'` 复跑提供的独立复验脚本副本。内含两项 Playwright 交叉测试，限定 Alpha 的共享仓反例停用和 Wiki 汇总补写均通过。单独计数 |

### 全量回退核对

- 执行前已取消设置 `PYTEST_ARGS`、`PYTEST_ADDOPTS`、`PYTEST_PLUGINS` 和 `PYTHONWARNINGS`。相对 HEAD，`contracts/api.md`、`contracts/api/openapi.json` 及工作区中已有的 `contracts/ports.md`、`backend/tests/affected/rules.py` 触发全量回退。另有 1 条 `ROOT_FIXTURES` 和 198 条 `UNKNOWN_IMPACT` 静态提示，涉及既有工作区、Web 及验收材料。这些提示没有导致回退。
- 原始报告位于 `.local_runtime/affected/run-05qg9lqi/report.json`。命令退出码为 0，`mode=full`、`status=PASSED`、`selected=executed=total=1355`。逐项核对分配、执行阶段、退出码和清理记录，各节点恰好执行一次，6 个 worker 均为 `cleanup=verified`。唯一跳过项 `tests/contracts/test_agent_runtime.py::test_live_icode_zero_business_data` 未启用 `BWD_RUN_LIVE_ICODE_SMOKE=1`。
- 此次全量覆盖[最终代码及契约](code.sha256)。按 [AGENTS.md §5.1](../../../../AGENTS.md) 复用回退结果，未另跑重复的并行或串行全量。[test.log](test.log) 与 [affected.log](affected.log) 是同一次运行。

## 浏览器验收口径

[AGENTS.md §6](../../../../AGENTS.md) 与 [DESIGN_SYSTEM.md §5](../../../../web/DESIGN_SYSTEM.md) 和工单一致。保留[现有监听器](../../../../web/e2e/runtime.ts)及原始统计。正式截图和所有正向流程要求原始控制台错误为 0。仅下列四个显式负向用例各允许一条与原生请求严格匹配的资源日志。请求方法、完整 URL、HTTP 状态、资源错误文案和空参数均需符合预期。

| `make web-verify` 场景 | 页面用例 | 原始 console.error | 非预期 console.error | pageerror / HTTP 5xx / 横向溢出 |
|---|---:|---:|---:|---:|
| 常规页面，含两条新回归及六张正式截图 | 34 | 0 | 0 | 0 / 0 / 0 |
| 无关联 PAT 图谱 POST 404 | 1 | 1 | 0 | 0 / 0 / 0 |
| 显式与默认快照的编辑 PUT 409 | 2 | 2 | 0 | 0 / 0 / 0 |
| Wiki 写入竞争 POST 409 | 1 | 1 | 0 | 0 / 0 / 0 |

另有 1 项 Git 路径测试不打开页面。下列六张图均为本轮真实本地后端的 1440 × 900 截图，已逐张复核并与上级目录同步。

[01 浅色](01-main-light.png) · [02 深色](02-main-dark.png) · [03 图谱与抽屉](03-interactive-graph-edge-and-drawer.png) · [04 Wiki 三栏](04-interactive-wiki-3col-conflict.png) · [05 真实空态](05-empty-state.png) · [06 嵌入](06-embed-mode.png) · [尺寸与文件校验](screenshots.log)

所有操作仅使用临时服务和真实本地 Git 仓。未连接企业系统或执行生产发布。Vite 提示部分分块大于 500 kB，终端颜色提示与浏览器日志单独统计。工单 13 和第 1 轮的归档证据保留原件。
