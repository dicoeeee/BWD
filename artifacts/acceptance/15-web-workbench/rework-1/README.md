# 工单 15 第一次返工 · Skill 演进工作台

基线 `main@a08771b` 与工单 15 初次交付的未提交改动。状态保持 `in_review`，等待三方复验。[返工清单](files.txt)记录相对初次交付的改动。[初次交付](../README.md)及六张原图保留。

## 三个 P1 的处理结果

| 问题 | 修复及验证 | 截图 |
| --- | --- | --- |
| 运行配置保存后建单 500 | Skill 注册与更新表单在提交前拦截非法键值。写 DTO 与 S8 共用环境配置校验，数值、布尔、嵌套对象、空键、含等号的键及 NUL 均由服务端以 422 拒绝。历史非法字典仍可读取和修正，创建建议时返回 409，事务不留提案。界面把 `{"RETRIES":3}` 修正为 `{"RETRIES":"3"}` 后成功定向修订，进入待审。 | [原故障](before-settings.png) · [保存前拦截](after-settings.png) |
| 旧表单意外重启绑定 | 表单只 PATCH 改动字段，原样携带 `expected_updated_at`。服务端在注册表写锁内比较完整时间戳。旧表单仅改仓库，另一请求先停用，旧提交返回 409。刷新后看到原仓库和停用状态。再次修改仓库后状态仍为 inactive，新旧仓库均命中 project 绑定。旧客户端省略前置条件时保留原先的部分更新语义。 | [原故障](before-binding.png) · [冲突现场](binding-conflict.png) · [刷新重提后的解析](after-binding.png) |
| 已采纳建议无法恢复 | 已采纳且尚未通过 S8b 的建议支持用原 Diff 重跑 S8a、编辑或驳回。重跑仍校验旧摘要及回执，生成新回执并退出可合并列表，重新采纳后才能参与 S8b。基线变化后首次合并返回 409，实测刷新、原 Diff 重检、重新采纳、再次合并均成功。已验证和已驳回的建议没有重审入口。 | [原故障](before-s8b.png) · [可恢复入口](s8b-conflict.png) · [验证通过](after-s8b.png) |

## 真实冲突与验收口径

保留 `AGENTS.md` §6 和 `web/DESIGN_SYSTEM.md` §5 原文。是否将工单 15 的四个预期 409 纳入统一命令仍搁置。标准验收与补充验证各自独立执行，分别计数。

- `make web-verify` 对工单 15 所有常规用例和六张正式截图要求 raw console.error、pageerror、HTTP 5xx、横向溢出均为零。工单 14 的四个例外沿用原有精确匹配。工单 13 的一项 Git 路径解析测试不创建页面。
- `make web-workbench-conflicts` 单独运行 [四个 Chromium 交互场景](../../../../web/e2e/15-workbench-conflicts.spec.ts)，使用独立的一次性 PostgreSQL、MinIO 桶、本地 Git 与真实 FastAPI。每例对指定方法和完整 URL 恰好产生一次真实 409，必须匹配一条同 URL、精确状态文案、零参数的原生资源日志。缺失、多出或不匹配均失败。四例的原始 console.error 合计为 **4**，非预期 console.error、pageerror、HTTP 5xx 和横向溢出均为零。原始记录见 [conflicts.log](conflicts.log)。没有过滤控制台事件，没有改写业务响应，冲突截图不占用正式截图名额。
- 已移除静态 HTML 抽检测试。抽检通过补录迟到证据并重跑真实 W44 分析触发冲突。页面点击刷新后定位到原卡，旧评语已清空，核对新指纹并使用新摘要评分成功。[冲突前例](before-grade.png) · [刷新后评分](after-grade.png)
- 采纳冲突由另一个请求真实修改 Diff 触发。浏览器提交旧摘要及回执被拒，点击刷新后展示新的 Diff，再用新回执采纳成功。[冲突前例](before-approval.png) · [刷新后采纳](after-approval.png)
- `before-*` 为本次独立验收提供的原始现场，来自 `.local_runtime/review15-LVTvyevs/`。返工后使用独立测试库，样本内容和生成 ID 可不同。

## 验证命令

| 命令 | 结果 |
| --- | --- |
| `make test PYTEST_ARGS='tests/ticket11a/test_workbench_review.py -k "legacy or binding or invalid" --tb=short'` | [修复前 10 failed、1 passed](red.log)。原 API 已支持重新审核，原界面没有入口。 |
| `make test PYTEST_ARGS='tests/ticket11a/test_workbench_review.py tests/ticket11a/test_registry.py tests/workbench/test_s8_registry_engine.py tests/workbench/test_s8_review.py tests/workbench/test_weekly_trend.py'` | [35 passed](targeted.log) |
| `make arch-check` | [导入契约 7 项、架构测试 7 项、Ruff、mypy 219 个文件和 ESLint 均通过](arch-check.log) |
| `make openapi` | [两次导出 OpenAPI 和前端类型 SHA-256 一致](openapi.log) |
| `git diff --exit-code a08771b -- contracts/db backend/alembic backend/src/bwd/kernel/models` | [数据库结构、迁移、ORM 零差异](schema-zero-diff.log) |
| `make test-affected` | [全量回退，1,367 passed、1 skipped、0 pytest warnings，耗时 446.13 秒](test.log) |
| `make web-verify` | [类型检查、构建通过，51 passed。本票 12 项的四项错误计数均为零](web-verify.log) |
| `make web-workbench-conflicts` | [4 passed，四个真实 409 均刷新恢复](conflicts.log) |

按 AGENTS.md §5.1 使用最终后端代码的一次全量回退，运行前已取消设置 PYTEST_ARGS、PYTEST_ADDOPTS、PYTEST_PLUGINS 和 PYTHONWARNINGS。测试映射、API 契约与 OpenAPI 导出变更触发 FULL_FALLBACK。报告为 `mode=full`、`status=PASSED`、`selected=executed=total=1368`。逐节点核对，每个用例恰好执行一次，六个工作进程均正常退出且清理已确认。唯一跳过项为 `tests/contracts/test_agent_runtime.py::test_live_icode_zero_business_data`，未开启 `BWD_RUN_LIVE_ICODE_SMOKE=1`。原始报告位于 `.local_runtime/affected/run-f0fscvbr/report.json` 和同目录六个工作进程报告。工作区原有未跟踪文件和 Web 文件产生的 UNKNOWN_IMPACT 提示不影响全量选择。后续 Web 专用命令和浏览器用例独立验证。全程使用本地 mock 环境，未连接企业服务，保留 Vite 大分块提示。

两次 Web 验证均已确认临时数据库和桶完成清理。标准命令完成 115 次控件边界检查，补充命令完成 12 次，越界均为零。已逐张检查本轮六张 1440×900 正式截图。

## 正式截图

[浅色模式库](01-main-light.png) · [深色模式库](02-main-dark.png) · [条款确认与分栏 Diff](03-interactive-proposal-diff-spec-review.png) · [抽检队列](04-interactive-audit-sampling.png) · [真实查询空态](05-empty-state.png) · [嵌入模式](06-embed-mode.png)
