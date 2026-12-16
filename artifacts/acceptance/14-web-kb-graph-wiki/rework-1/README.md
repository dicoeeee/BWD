# 工单 14 · 第 1 轮返工复验

2026-12-15 · `main@b01f6ef` · `in_review`。只处理本轮五项问题。保留既有工单 14 工作区，未提交 Git，未启动工单 15。前置 07、13 已签收。[工单](../../../../tasks/14-web-kb-explorer-graph-and-wiki-migration.md) · [状态板](../../../../tasks/STATUS.md) · [本轮文件](files.txt)

## 五项回归

| 问题 | 修复前的实测现象 | 本轮验证 |
|---|---|---|
| P1-1 紧急停用 | Alpha Wiki 冷启动后，停用反例的候选树少了此前已发布的 Wiki 文件，工单 12 发布返回 409 | `candidate/disable-*` 专用新分支的父提交等于线上仓库锁定的 SHA。检查完整 Git 树，唯一差异是目标反例的 `ai_access`，其余仓库沿用线上提交。真实冷启动及紧急停用均返回 200，线上指针切换完成。过期快照和分支重名均拒绝。常规 `candidate/kb` 继续校验分支头和文件 blob |
| P1-2 编辑冲突 | 无快照参数进入，遇到 409 后他人切换线上版本，刷新导致抽屉卸载 | 冲突发生时将原快照写入当前 URL，刷新后保留抽屉和草稿。实测切换核对快照两次，原 SHA 不变。点击采用后，按核对的 SHA 和快照提交原草稿成功。[修复前](before-draft.png) · [修复后](after-draft.png) |
| P1-3 Agent 原文 | 多产品审核员看到同一公共案例混入两个产品的冲突提示 | 多产品审核员查看公共条目时默认仅看公共仓，可切换到 Alpha 或 Beta。产品条目限定其所属产品，单产品身份沿用该产品。后端比较 Alpha、Beta、Gamma 的真实工具读取，浏览器逐字比对 Alpha、Beta。结构化卡片仍含两个产品的关联，编辑原文及 Skill 切换均不受预览选择影响。[修复前](before-preview.png) · [修复后](after-preview.png) |
| P1-4 Wiki 补写 | 抽检通过，审批已落库，其他文件提交导致 409，汇总和行内均缺少补写入口 | 汇总和对应行都识别已批准但没有 Git 回执的状态。刷新页面后通过行内按钮补写，提交相同的非空 `expected_blob_sha`，从 1/2 变成 2/2，已写入行未重发。真实内容冲突仍禁勾选、禁直接批准，只允许三栏核对和退审。[修复前](before-wiki.png) · [修复后](after-wiki.png) |
| 验收日志 | 去掉页面请求代发后，原生 404 和 409 各触发浏览器资源错误，旧门禁失败 | [监听器](../../../../web/e2e/runtime.ts) 保留全部原始事件。只有显式负向用例可匹配一条来自对应 fetch 请求的浏览器资源错误，严格核对方法、完整 URL、状态码、原生文案和空参数。多一条、缺一条、错地址或应用报错均失败 |

## 命令与证据

测试使用仓库锁定环境。后端验收前取消设置 `PYTEST_ARGS`、`PYTEST_ADDOPTS`、`PYTEST_PLUGINS` 和 `PYTHONWARNINGS`。

| 命令 | 结果 |
|---|---|
| 新增专项及 `make web-e2e` | [修复前日志](red.log) 记录 3 个后端失败及 6 个浏览器失败。浏览器使用修复前的构建产物，随后将新增用例和公共辅助函数拆分到独立文件 |
| `make test PYTEST_ARGS='tests/kb/test_web.py tests/kb/test_http.py tests/kb/test_snapshots.py tests/kb/test_lifecycle_search.py tests/kb/test_wiki_migrations.py tests/contracts/test_kb_git.py tests/release/test_kb_release.py tests/ticket11c/test_graph.py tests/integration/test_anti_03.py tests/workbench/test_anti_03_replay.py -rs --tb=short'` | [49 passed](targeted.log)，含 Git 并发、发布、Wiki、图谱及 ANTI-03 |
| `make openapi` 连续两次 | [JSON 和 TypeScript 的 SHA-256 一致](openapi.log)。[API 契约](../../../../contracts/api.md) 新增 `agent_product` 语义，[Git 端口](../../../../contracts/ports.md) 说明同仓固定提交建分支。[表结构零差异](schema-zero-diff.log) |
| `make arch-check` | [7/7 导入契约、7/7 架构测试、Ruff、严格 mypy 219 文件、ESLint 通过](arch-check.log)。另检查 `web/src` 唯一 G6 导入为 `components/graph/KnowledgeGraph.tsx` |
| `make test-affected` | [全量回退](affected.log) 通过，6 个 worker，1,354/1,354 个节点，1,353 passed、1 skipped、0 条 pytest 告警，410.89 秒 |
| `make test-parallel` | [最终并行全量](test.log) 通过，6 个 worker，1,353 passed、1 skipped、0 warnings。[逐 worker 核对](parallel-summary.log) · [1,354 个节点与结果](nodes.tsv) |
| `make web-verify` | [类型检查、构建和 37 个 Playwright 用例通过](web-verify.log)，其中工单 14 有 13 项。临时库和桶已清理 |

### 后端全量核对

- `make test-affected` 在后端代码及契约生成完成后执行，原始报告位于 `.local_runtime/affected/run-n1wy7j5l/report.json`。回退原因是 `backend/tests/affected/rules.py`、`contracts/api.md`、`contracts/api/openapi.json` 和 `contracts/ports.md` 命中全局变更规则。报告为 `mode=full`、`status=PASSED`、`selected=executed=total=1354`。
- 选测阶段另有 1 条 `ROOT_FIXTURES` 和 176 条 `UNKNOWN_IMPACT` 静态提示，涉及既有工作区文件、Web 与验收产物。它们没有触发本次全量回退。未删除、隐藏或暂存任何既有文件来缩小测试范围。Web 运行器重生成的工单 13 图片已按运行前原件恢复并核对。
- 根据本轮明确要求，等选测退出后在最终代码上单独执行一次 `make test-parallel`。未运行串行全量。原始目录为 `.local_runtime/parallel/run-cuzv_te1/`。两次收集清单和执行结果一致。逐项核对 worker 分配、各阶段执行日志、结果、跳过原因和临时资源清理。无缺失、重复或额外节点，所有 worker 的清理状态均为 `verified`。
- 仅允许 `tests/contracts/test_agent_runtime.py::test_live_icode_zero_business_data` 在 setup 跳过，原因为未设置 `BWD_RUN_LIVE_ICODE_SMOKE=1`。专项、回退与最终验收的计数分开报告。
- [代码 SHA-256](code.sha256) 覆盖本次全量验收时工单 14 工作区相对 HEAD 变化的后端、契约和 Web 文件，含首轮交付中沿用的文件。[本轮清单](files.txt) 只列返工触及的文件和本轮证据。

## 浏览器实测口径

[原有场景与冷启动发布](../../../../web/e2e/14-web-kb-graph-wiki.spec.ts) · [跨快照草稿、单产品原文和 Wiki 补写](../../../../web/e2e/14-web-kb-rework.spec.ts) · [隔离样本](../../../../web/e2e/kb_samples.py) · [并发写入](../../../../web/e2e/wiki_peer.py)

| 场景 | 用例 | 原始 console.error | 非预期 console.error | pageerror / HTTP 5xx / 横向溢出 |
|---|---:|---:|---:|---:|
| 常规页面，覆盖全部正式截图 | 32 | 0 | 0 | 0 / 0 / 0 |
| 未关联 PAT 的图谱 POST 404 | 1 | 1 | 0 | 0 / 0 / 0 |
| 显式及默认快照的条目 PUT 409 | 2 | 2 | 0 | 0 / 0 / 0 |
| Wiki 审批 POST 409 | 1 | 1 | 0 | 0 / 0 / 0 |

另有 1 项 Git 路径解析测试不打开页面。85 次控件检查均无违规。Vite 提示部分构建分块超过 500 kB。Playwright 进程的终端颜色提示与浏览器日志分开记录。

- 应用请求使用浏览器原生 fetch，没有改写 `window.fetch` 或替换业务响应。独立客户端用于创建并发编辑、调用发布接口及读取 Agent 对照文本，页面预览本身不调用工具或消耗 Agent 预算。乱序用例只延迟旧图谱请求放行。
- Wiki 竞争仅在隔离的本地测试服务上，对指定迁移单插入一次真实的其他文件提交。审批、分支头冲突、补写与回执均走原有后端逻辑。未连接企业 Wiki、企业 Git、生产发布或常驻 Celery。
- 六张正式图片均来自本地 FastAPI、PostgreSQL、MinIO 和真实临时 Git 仓。已逐图复核并核对与上级目录的[尺寸及哈希](screenshots.log)。返工对照图分开留存，负向交互没有用于正式截图。

| 1440 × 900 | 复核内容 |
|---|---|
| [01 浅色](01-main-light.png) · [02 深色](02-main-dark.png) | 同名案例按仓库区分，主题和 Skill 切换后图谱、筛选和工具栏边界正常 |
| [03 关系与抽屉](03-interactive-graph-edge-and-drawer.png) | 声明路径和 blob、冲突边、五段正文、反例与一跳图 |
| [04 Wiki 三栏](04-interactive-wiki-3col-conflict.png) | 冻结来源、人工编辑的 Git 文件、拟合入差异和退审操作 |
| [05 空态](05-empty-state.png) · [06 嵌入](06-embed-mode.png) | 真实无结果页面，嵌入页隐藏顶栏与侧栏 |
