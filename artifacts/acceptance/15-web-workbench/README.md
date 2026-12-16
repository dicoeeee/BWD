# 工单 15 · Skill 演进工作台验收记录

基线为 `main@a08771b`，前置工单 11b、13 已签收。入口为 `/workbench`。本次只交付菜单 ③，等待三方验收。详见 [文件清单](files.txt)。

## 验收路径

| 子页 | 核对内容 |
| --- | --- |
| 问题模式库 | 按主分类和状态筛选，按标题、ID 或分类搜索。切换至全部 Skill 后只读，每条保留所属 Skill。按周汇总有效任务，悬停折线显示分子、分母及占比，空分母断线。忽略仅适用于持续状态，可恢复。合并保留原锚点，图谱链接固定当前快照。 |
| 待审建议 | 按 Skill 选取建议，查看冻结关联的可见证据卡、归因、仓库与 Shiki Diff。条款确认使用行为 ID，Profile 变更核对受影响样本及新旧期望，修改引用版本会清除该项确认。编辑后先重跑 S8a，基于新回执重新确认采纳。S8b 限同 Skill 已采纳建议，回执展示实际合并 ID。 |
| 企业配置浏览 | 可见注册表、依赖绑定、四级解析测试、生效文件和定向修订。按服务端审核资格控制写入口，写 API 仍独立校验。绑定用 PATCH 停用，保留历史。未配置离线套件的 Skill 只支持探索试跑。 |
| 归因抽检 | 按周展示上限和分配方式、证据与判定、指纹复用标识。提交所见分析摘要，判错需原因。准确率仅按已评卡计算，零已评时显示「尚未抽检」。 |

### 统计与隔离

- 模式库按各 Skill 分析游标取最近四个 UTC 周，首次回放没有游标时取最新归因周。任务按 ID 去重，普通通过和合法交接留在分母内，剔除不可抗力，符合条件的成员计入最终存续模式。周报保持所选周和筛选口径。没有归因周时不推算日期。
- 证据卡成员按创建时的卡 ID 固定，返回可见卡当前的分类、归因与轮次摘要。读取沿用原有授权过滤，不扩张仓库、产品或项目权限。无新增表、迁移或 ORM 字段。
- Playwright 使用一次性 PostgreSQL、MinIO 桶、本地 Git 与真实 FastAPI，沿用多 Skill 演示种子。仅测试库补充三种生命周期状态，向本地编译 Skill 播种 20 个任务，实跑 W41 和 W44 归因，验证两组总数相同但方向相反的趋势和指纹复用。未改动日常演示库。

## 命令与日志

| 执行命令 | 结果 |
| --- | --- |
| `make test PYTEST_ARGS='tests/workbench/test_weekly_trend.py'` | [实现前两项预期失败](red.log)，缺少 weekly_trend |
| `make test PYTEST_ARGS='tests/workbench/test_weekly_trend.py tests/workbench/test_weekly.py tests/workbench/test_patterns.py tests/ticket11a/test_workbench_scopes.py tests/workbench/test_s8_review.py tests/workbench/test_anti_03_replay.py'` | [33 passed](targeted.log) |
| `make test-affected` | [全量回退及逐节点核对](test.log)，1,356 passed、1 skipped、0 pytest warnings，耗时 428.86 秒 |
| `make arch-check` | [7 项导入契约、7 项架构测试、Ruff、mypy 219 个文件、ESLint 均通过](arch-check.log) |
| `make openapi` | [OpenAPI 和前端生成类型两次导出 SHA-256 一致](openapi.log) |
| `git diff --exit-code a08771b -- contracts/db backend/alembic backend/src/bwd/kernel/models` | [数据库结构零差异，另查未跟踪文件](schema-zero-diff.log) |
| `make web-verify` | [类型检查和生产构建通过，Playwright 50 passed](web-verify.log) |

按 AGENTS.md §5.1，后端全量使用最终后端状态的 `make test-affected`。运行前已取消设置 PYTEST_ARGS、PYTEST_ADDOPTS、PYTEST_PLUGINS 和 PYTHONWARNINGS。测试映射、API 文档与导出契约变更触发 FULL_FALLBACK。退出码 0，mode=full，status=PASSED，selected=executed=total=1357。六个工作进程的分配与采集节点逐一对应，清理全部 verified。唯一跳过为未启用 `BWD_RUN_LIVE_ICODE_SMOKE=1` 的 `test_live_icode_zero_business_data`。未重复执行全量。原始报告位于 `.local_runtime/affected/run-2wmhusam/report.json` 和同目录的 `w1` 至 `w6`。选择器对工作区既有未跟踪文件及 Web 文件的 UNKNOWN_IMPACT 提示保留在日志中，不影响全量选择。

### 浏览器与冲突覆盖

本票 11 项全部通过，逐项 raw console.error=0 / pageerror=0 / 5xx=0 / overflow=0。六张 1440×900 截图已逐张目检。全套 50 项中有一项工单 13 的 Git 路径解析测试不创建页面。其余 49 项保留原始页面计数，113 次控件边界检查零违规。

- 工单 15 的所有正向交互和六张截图使用真实后端，未拦截或改写业务响应。每项都保留控制台、页面异常、服务端错误和布局监听。工单 14 历史套件的四项原生 404/409 资源日志按设计系统 §5 原样记录并严格匹配。
- 审核摘要和回执分别过期、跨 Skill 合并及混选，通过 Playwright 请求上下文向真实 API 提交反例。抽检过期经生产类型客户端验证真实 409、队列未变，并在 Playwright 运行器渲染同一个冲突提示组件。此项沿用工单 13 的服务端渲染方式，不覆盖 Chromium 原生失败请求后点击刷新。常规审核、编辑、合并及抽检由浏览器直接提交。
- 仅验证本地 mock 环境，没有接入企业服务。构建保留 Vite 大分块提示。

## 六张真实截图

[浅色模式库](01-main-light.png) · [深色模式库](02-main-dark.png) · [条款确认和分栏 Diff](03-interactive-proposal-diff-spec-review.png) · [20 张归因抽检队列](04-interactive-audit-sampling.png) · [真实空查询](05-empty-state.png) · [嵌入模式](06-embed-mode.png)
