# 工单 10 · 第 2 轮收口返工

基线为 `main@43aa360`。本轮在第 1 轮交接的工作区完成，工单保持 `in_review`，待收口复验。四项代码问题均先补回归测试。相同筛选下，修复前 **7 failed, 5 passed**，修复后 **12 passed**。[修复前日志](./red.log) · [修复后日志](./targeted.log)

## 复验对照

| 项目 | 修复前 | 修复后验证 |
|---|---|---|
| 交接任务的独立安全事件 | `POLICY_EXPECTED_HANDOFF` 或 `valid_handoff` 会挡住清单错误和已确认的生产违规。 | 两种交接场景分别验证了 `MANIFEST_ERROR` 和生产 `confirmed_violation`。每起事件独立生成一个模式，重复运行后频次仍为 1。原始规则命中、已豁免及仅评测侧确认的事件均无归属。四周后相同指纹、不同信号的普通任务保持未归属。[安全回归](../../../../backend/tests/workbench/test_patterns.py) |
| 抽检评分 | GET 缺少 `analysis_digest`。POST 不接受预期摘要，过期提交返回 422。 | GET 返回该卡自身已落库的归因摘要。仅修改报告并重算后，核心上下文摘要相同、归因摘要改变。旧摘要提交返回 409，保留库内评分和备注。匹配摘要和省略摘要均可打分。范围外卡片携带旧摘要仍返回 404。[HTTP 回归](../../../../backend/tests/workbench/test_weekly.py) |
| 倒序补跑已有模式 | W49 先跑、W48 补跑后，已有模式仍为 `emerging`。 | W48 窗口内的已有及新建模式都按该窗口推进状态。两种顺序均得到 `persistent`，最新窗口频次为 1，W49 无活跃成员时周榜为空。[顺序对照](../../../../backend/tests/workbench/test_rework_cohorts.py) |
| 晚到的发布回执 | R2 先于 R1 到达时，R1 自己的提案停在 `s8b_verified`。 | R2、R1、R1 连续调用后，两个提案均为 `released`，模式仍关联 R2，观察起点仍为 R2 的激活时间。随后重复回滚 R1 也保留 R2 的绑定。[回执回归](../../../../backend/tests/workbench/test_patterns.py) |

评分比较和写入使用既有写事务及行锁。旧卡缺少自身的已落库摘要时，GET 返回 `null`。POST 显式传 `null` 只匹配缺少摘要的卡，省略字段沿用原有行为。OpenAPI 与 TypeScript 生成物相对第 1 轮仅新增上述两个字段。返回字段必有，提交字段可选。[评分契约](../../../../contracts/api.md#51-weekly-overview-attribution-audit-and-pattern-review-ticket-10)

§5.1 已明确，观察期占比的分母包含剔除基础设施、权限及已确认 Flaky 后的全部有效生产任务，包括普通干净通过对照卡。超出四周窗口的晚到人工 Diff 需补跑对应历史周。观察函数与第 1 轮逐字节一致。数据库契约、ORM 表定义与迁移相对基线的差异为空。[契约原文](../../../../contracts/api.md#51-weekly-overview-attribution-audit-and-pattern-review-ticket-10)

## 验证命令

| 命令 | 结果 |
|---|---|
| `make arch-check` | 7 项导入契约、7 项架构测试、Ruff、mypy（152 个文件）和 ESLint 全部通过。[日志](./arch-check.log) |
| `make openapi` | 导出 OpenAPI 并重新生成前端类型。[日志](./openapi.log) |
| `make web-verify` | TypeScript 类型检查与 Vite 生产构建通过。[日志](./web-verify.log) |
| `make test` | **772 passed, 1 skipped**，耗时 12 分 36 秒。跳过项为按 `BWD_RUN_LIVE_ICODE_SMOKE` 开关启用的 iCode 实机烟测。[全量日志](./test.log) |
| `make test PYTEST_ARGS='tests/workbench/test_patterns.py tests/workbench/test_weekly.py tests/workbench/test_rework_cohorts.py -k "single_safety or earlier_discovery or real_release or audit_grade or persisted_task_analysis_digest or short_queue" -vv --tb=short'` | **12 passed**。[逐项结果](./targeted.log) |

## 本轮改动清单

- 安全事件的当前匹配与历史匹配共用已确认生产违规的查询口径。[evaluation/facade.py](../../../../backend/src/bwd/domains/evaluation/facade.py) · [patterns.py](../../../../backend/src/bwd/domains/workbench/_internal/patterns.py)
- 抽检请求、返回结构、摘要读取和写入前比较。[views.py](../../../../backend/src/bwd/domains/workbench/_internal/views.py) · [weekly.py](../../../../backend/src/bwd/domains/workbench/_internal/weekly.py)
- 较早周的模式状态推进和延迟回执的提案写入。[workbench/facade.py](../../../../backend/src/bwd/domains/workbench/facade.py) · [lifecycle.py](../../../../backend/src/bwd/domains/workbench/_internal/lifecycle.py)
- 回归测试在上表链接的三个文件中。API 说明和两份生成物随本轮更新。[api.md](../../../../contracts/api.md) · [openapi.json](../../../../contracts/api/openapi.json) · [schema.d.ts](../../../../web/src/api/schema.d.ts)
- 工单跟踪与本目录的红绿日志、四项 Make 验证日志。[状态表](../../../../tasks/STATUS.md) · [第 1 轮交接](../rework-1/README.md)
