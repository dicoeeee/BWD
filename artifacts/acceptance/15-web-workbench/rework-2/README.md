# 工单 15 第 2 轮返工 · 将冲突恢复纳入标准验收

2026-12-15，基线 `main@a08771b`。状态保持 `in_review`，等待三方复验。[本轮改动清单](files.txt)以[第 1 轮返工](../rework-1/README.md)为起点。上一轮仅更新了已改名的测试源码链接，日志和截图原样保留。

## 验收结果

运行一次 `make web-verify` 即覆盖完整 Web 验收。类型检查、生产构建和 56 项测试均通过。使用本地一次性数据库、MinIO 桶、本地 Git 和真实 FastAPI，外部服务使用 mock。临时资源已清理。构建保留 Vite 大分块提示。

| 范围 | 常规页面 | 负向页面 | 无页面测试 | 原生资源日志 | 非预期错误 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 工单 13 | 23 | 0 | 1 | 0 | 0 |
| 工单 14 | 11 | 4 | 0 | 1 条 404 和 3 条 409 | 0 |
| 工单 15 | 12 | 4 | 1 | 4 条 409 | 0 |
| 合计 | 46 | 8 | 2 | 8 | 0 |

54 个页面的应用控制台错误、未捕获异常、HTTP 5xx 和横向溢出均为 0。127 次控件边界检查无违规。两项无页面测试分别验证 Git 路径解析和预期错误匹配。详见[完整原始日志](web-verify.log)、[逐条核对](audit.log)和[本票第 50 至 56 项日志节选](targeted.log)。

## 四项真实冲突

| 场景 | 触发 409 的操作 | 页面恢复和最终结果 |
| --- | --- | --- |
| 归因抽检 | 迟到证据触发重新分析后用旧摘要评分 | 刷新同一卡片，旧评语清空，使用新摘要[评分成功](after-grade.png) |
| 采纳建议 | 另一个请求更新 Diff，页面使用旧摘要和回执 | 刷新显示新 Diff，使用新回执[采纳成功](after-approval.png) |
| 绑定编辑 | 另一位审核人先停用绑定，再提交[旧表单](binding-conflict.png) | 刷新后仅修改仓库，绑定保持停用，[两个仓库都回落至项目绑定](after-binding.png) |
| S8b 合并 | 采纳后配置变化，旧基线[合并受阻](s8b-conflict.png) | 刷新后用原 Diff 重跑 S8a，重新采纳并[通过 S8b](after-s8b.png) |

四次重试均返回 200。另有[运行配置拦截](after-settings.png)正向回归。以上截图均为补充证据。

## 统一规则与防误判

- [AGENTS.md §6](../../../../AGENTS.md#6-workflow--mandatory-completion-deliverables) 和 [设计系统 §5](../../../../web/DESIGN_SYSTEM.md#5-mandatory-playwright-visual--functional-verification) 按测试场景规定预期错误。四个[工作台冲突用例](../../../../web/e2e/15-workbench-conflicts.spec.ts)由默认测试集发现。移除原有专用配置、启动参数和单独的 Make 目标。
- [页面监听](../../../../web/e2e/runtime.ts)在触发前按配置的源、路径、查询参数、方法和状态声明一次预期请求。[匹配规则](../../../../web/e2e/browser-errors.ts)逐一核对真实 fetch、完整 URL、状态和 Chromium 原生日志的精确文案及零参数。保留原始计数和事件，未过滤日志或改写业务响应。
- [规则测试](../../../../web/e2e/15-workbench-rework.spec.ts)验证未声明、缺失、重复、方法或查询参数错误、状态不符、非 fetch、混入应用报错、文案或参数不符均拒绝。工单 13、14、15 正式截图共用截图检查，禁止同一页面在声明负向场景的前后采集正式截图。工单 14 只调整测试的截图调用，原四个场景的业务断言未改动。
- [修复前记录](red.log)包含上轮标准日志缺少四项真实冲突的核查，以及新增规则测试在匹配模块实现前的类型检查失败。

## 其他验证

- `make arch-check` 的 7 项导入契约、7 项架构测试、Ruff、mypy 219 文件和 ESLint 通过。[架构日志](arch-check.log)
- `make openapi` 后核对两个生成文件的 SHA-256，与上一轮一致。[导出日志](openapi.log)
- `git diff --exit-code a08771b -- contracts/db backend/alembic backend/src/bwd/kernel/models` 通过，另查未跟踪文件。后端、契约和 Web 业务代码与本轮开始时一致。[结构检查](schema-zero-diff.log)
- 按 AGENTS.md §5.1 复核上一轮 `make test-affected` 全量回退的六份工作进程报告。后端代码未变化，本轮未重跑后端全量。1,368 个节点各执行一次，1,367 通过，1 跳过，0 pytest 警告。未启用 `BWD_RUN_LIVE_ICODE_SMOKE=1`，仅跳过真实 iCode 烟测。[核对记录和原始后端日志](test.log)

## 正式截图

已逐张检查六张 1440×900 正式截图，均来自原始控制台错误为零的常规页面。

[浅色模式库](01-main-light.png) · [深色模式库](02-main-dark.png) · [条款确认与分栏 Diff](03-interactive-proposal-diff-spec-review.png) · [抽检队列](04-interactive-audit-sampling.png) · [真实查询空态](05-empty-state.png) · [嵌入模式](06-embed-mode.png)
