# 工单 14 · 菜单 ② 知识与案例库

> [第 2 轮返工复验](rework-2/README.md) 修复限定产品可读的共享仓条目停用入口，统一原生 404／409 的验收口径。六张正式截图已同步为第 2 轮实拍。下文及本目录日志保留初次交付记录。[第 1 轮证据](rework-1/README.md) · [最新 Web 日志](rework-2/web-verify.log)

2026-12-15 · 基线 `main@b01f6ef` · `in_review`，待三方验收。未提交，未启动工单 15。前置工单 07、13 在 [状态板](../../../tasks/STATUS.md) 已签收。[需求和验收条件](../../../tasks/14-web-kb-explorer-graph-and-wiki-migration.md) · [改动文件清单](files.txt)

## 交付范围

- `/kb` 默认展示“Java 编译目标”示例检索，可替换关键词。仓库、作用域层级、生命周期、AI 访问、类型和企业分类都在服务端召回前过滤。切换 Skill 不改变 KB 查询、快照或可见仓库。未增加命中数统计。
- `POST /api/v1/kb/graph` 使用知识库已有的快照可见性检查。边带稳定 ID、声明仓库、路径和 blob。词表随快照回放。模式保留原始锚点，API 层通过工作台公开接口读取当前合并目标，并检查 Skill 和整组证据的权限。无可见关联案例时保留锚点和说明。
- G6 5.1.1 仅由 `KnowledgeGraph.tsx` 引入。支持单击、双击、边属性、仓库分组、图例过滤、Force / Dagre、缩放和展开画布。卸载时立即移除挂载点，异步绘制完毕后销毁旧图。Context7 查询未连通，生命周期对照 [G6 React 集成指南](https://g6.antv.antgroup.com/en/manual/getting-started/integration/react) 和本地锁定版本核对。查询按调用者、快照、中心和跳数隔离，并向请求传递取消信号。
- 条目详情提供结构化正文、反例、一跳图和只读 Agent 预览。编辑器保存原始 Git Markdown 和文件 blob 基线。历史 Diff 单独选择提交。冲突保留草稿，允许刷新并核对可用快照，未引入任意候选分支读取。公共仓晋升需要手动填写脱敏稿。紧急停用从线上条目准备独立候选分支、复合快照和发布深链。
- `/kb?tab=wiki` 支持按产品导入、查看批次和抽检阈值、逐条决策及失败重试。批准、抽检通过和 Git 写入分别展示。冲突审校按需读取冻结来源、当前文件及其提交和 blob，再对比草稿。仅支持只读核对和退审，保留原始置信度。

## 实跑记录

| 命令 | 结果 | 证据 |
|---|---|---|
| `make test PYTEST_ARGS='tests/kb/test_web.py'` | 实现前 3 项按预期失败，图谱和单条迁移返回 404，新增筛选字段返回 422 | [red.log](red.log) |
| `make test PYTEST_ARGS='tests/kb/test_web.py tests/kb/test_http.py tests/kb/test_lifecycle_search.py tests/kb/test_wiki_migrations.py tests/ticket11c/test_graph.py tests/integration/test_anti_03.py tests/workbench/test_anti_03_replay.py -rs'` | 21 passed，含 ANTI-03 和工作台回放 | [targeted.log](targeted.log) |
| `make arch-check` | 7/7 导入契约，7/7 架构测试，Ruff、严格 mypy 219 文件和 ESLint 全通过。另核查 G6 唯一导入点 | [arch-check.log](arch-check.log) |
| `make openapi` | HTTP 契约及 TypeScript 声明已更新，重复生成 SHA-256 一致。DDL、ORM、Alembic 零差异 | [openapi.log](openapi.log) · [schema-zero-diff.log](schema-zero-diff.log) |
| `make test` | 1,350 passed，1 skipped，0 warnings，耗时 1,857.21 秒 | [test.log](test.log) · [可选烟测](skip.log) |
| `make web-verify` | 类型检查和生产构建通过，Playwright 34 passed，含本票 10 项。77 次控件边界检查均通过 | [web-verify.log](web-verify.log) |

全量按任务单明确指定的串行 `make test` 执行。另用 `make test PYTEST_ARGS='tests/contracts/test_agent_runtime.py::test_live_icode_zero_business_data -rs'` 核对跳过原因，未开启 `BWD_RUN_LIVE_ICODE_SMOKE=1`。专项与全量计数不相加。

## 浏览器验收

[Playwright 用例](../../../web/e2e/14-web-kb-graph-wiki.spec.ts) 在构建产物上运行。33 个使用页面的测试记录了原始监听结果，均为 `console.error=0 / pageerror=0 / 5xx=0 / overflow=0`。另 1 个工单 13 的 Git 路径解析用例不使用浏览器页面。验收检查字体、图谱布局完成、可见画布尺寸和主题切换后唯一主画布。已核对全部 6 张 PNG 的尺寸和内容。

| 1440 × 900 | 复核重点 |
|---|---|
| [01 浅色](01-main-light.png) · [02 深色](02-main-dark.png) | Alpha 与公共仓的 `CASE-0001` 使用不同完整 ID，冲突和取代关系并存。切换到 `alpha-core-version` 保持原快照与仓库列表 |
| [03 图谱与抽屉](03-interactive-graph-edge-and-drawer.png) | 在主画布上点击边与案例，核对 `relations/cross_links.yaml`、完整 blob、反例警示、五段正文和一跳图 |
| [04 Wiki 三栏](04-interactive-wiki-3col-conflict.png) | Alpha 文件人工补充验证步骤后再次导入，右侧 Diff 显示草稿将删除哪些内容。退审后未达阈值，整批退回 |
| [05 真实空态](05-empty-state.png) | 限定仓库、产品作用域、已弃用和不存在的企业分类，服务端返回空数组 |
| [06 嵌入模式](06-embed-mode.png) | 顶栏和侧栏隐藏，保留检索、图谱与详情交互 |

### 验收数据与边界

- [隔离数据准备](../../../web/e2e/kb_samples.py) 在临时 PostgreSQL、MinIO 和本地 Git 仓库中追加候选提交、改名词表、软合并模式和两组 Wiki 记录。六张图均来自真实本地 HTTP 服务，没有改写业务响应。验收后已核对数据库与桶清理。临时快照和批次 ID 不能用于常驻演示库。
- 独立的乱序用例仅延迟旧快照响应。另两个无截图用例通过 Playwright HTTP 客户端发送预期失败的请求，原样转交状态与正文给页面，分别实测并发编辑 409 和无关联模式 404。日志记录了这两个状态，页面监听器未过滤消息。常规提交验证隐藏的反例仍在 Git 原文中，预览拼接的告警没有写回。
- Beta 用例先核对 2 个样本中已批准 1 条、写入 0 条，再通过剩余样本，核对 2 条写入。另两行按请求、响应交替顺序批准，最终写入 4 条。新批次验证到 HTTP 202 和导入中，已准备批次直接运行同一迁移域的填充操作。未实测长驻 Celery 调度、企业 Wiki 或企业 Git 服务。
- Vite 提示部分分块大于 500 kB，知识库页面按路由延迟加载。两跳图关系较密时可展开画布、缩放或点击图例筛选。工作台和发布中心只验证入口，未执行生产发布。
