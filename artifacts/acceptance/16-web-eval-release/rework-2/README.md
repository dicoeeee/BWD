# 工单 16 第二次返工 · 预览与首次执行一致性

2026-12-16，基线 `main@6400fab` 加工单 16 第一轮返工。当前为本地 Mock 自验，工单保持 `in_review`，等待三方复验。E1–E3 保持 `pending`。没有 Git 提交、企业联调或切流。

[本轮改动](files.txt) · [工单累计文件](ticket-files.txt) · [本轮浏览器用例](../../../../web/e2e/16-web-eval-release-plan.spec.ts) · [本轮后端用例](../../../../backend/tests/evaluation/test_preview_plan.py) · [第一轮补档的四组对比图](../rework-1/comparisons.md)

## 本轮 P1

两次复现都使用 `ci-self-healing-local`、`ds-v2.0`、同一候选、标签规则和重复次数。另一位审核人只修改 P0 状态，冻结数据集摘要保持不变。旧构建静默派发并给出 PASS。修复后两项首次提交均收到 `409 EVAL_PLAN_CHANGED`，原输入保留，提交禁用。确认最新计划后再提交，逐项核对基线和候选的样本 ID、实际版本及重复序号。

| 操作 | 旧构建 | 修复后 |
| --- | --- | --- |
| 将 `demo-tier-alpha-product` 标为疑似失效 | [预览](preview-reduced.png)为专属 P0 21 条、31 对、62 次、21.40 容器小时。[实际报告](before-reduced.png)为 20 条、30 对、60 次，实际 21.13 容器小时。 | [拒绝并显示移除项](after-reduced.png)。用户重新确认后实际 60 次与最新计划逐项相同。 |
| 两条同耗时 P0 对调状态 | [预览](preview-swap.png)和[实际报告](before-swap.png)均为专属 P0 20 条、30 对、60 次、20.73 容器小时、P95 374 分钟。[旧请求记录](web-red.log)显示 `demo-eval-012` 被 `demo-eval-045` 替换。 | [逐项提示移除和新增](after-swap.png)。统计值全部相同也会拒绝。重新确认后的 60 次运行均匹配。 |
| 已冻结批次重试 | 提交后再变更 P0 池，使用相同批次 ID 及请求。 | [原计划重放](web-verify.log)的 62 个运行 UUID 和冻结清单全部相同。超时重试也会携带原摘要和原请求。 |

两组旧构建对照来自第一次返工的真实 Web 构建及修改前的服务。修复前后分别使用隔离数据库，批次和候选 ID 可能不同。对比截图只用于诊断，不占用正式六图。

## 计划校验

1. [API 3](../../../../contracts/api.md) 返回 `planned_samples` 与 `plan_sha256`。摘要按样本 ID 和选入原因稳定排序，覆盖两臂版本、重复次数、样本归属及等级、两档 P0 的精确义务、Skill、数据集版本、标准标志和容量估算。执行清单与预览共用 `FrozenSample`。
2. Web 提交预览中的 `expected_plan_sha256`。首次冻结时服务端重新选样，在批次 ID 锁内先排除并发重放，再比较计划。摘要不符时无批次、无派发。后端测试同时断言没有调用触发函数，且批次表与运行表均无相应记录。
3. 已冻结批次只使用存档证据校验传入摘要，不重新选样。原有业务请求一致性检查与幂等键保持不变。摘要是请求前置条件，不写入数据库。为兼容不走预览的既有调用，HTTP 字段可选，未传摘要的客户端不享有预览一致性保护。当前 Web 必须取得摘要才可提交。

## 复验补充

- 单项编辑冲突恢复后等待热力图请求、列表 v3 与 cpp、后端回读，再检查当前画布已连接且宽高均大于 100。首次调试发现热力图有多层画布，最终按层校验并保留共用布局断言。[稳定性复测](edit-repeat.log) 在另三套独立临时数据库和桶中连续 3 次通过。该次数没有重复计入 Web 全量。
- 同版本状态冲突时，排除操作仍返回 409。点击重试后回读最新状态并清除旧告警。[刷新前的旧实现](before-exclusion.png) · [刷新后的新实现](after-exclusion.png)
- 第一轮返工的四组图片补入 `rework-1/`，取自两轮独立审核原图并记录来源校验值，未修改第一次返工原有截图和日志。

## 验收记录

| 命令或证据 | 结果 |
| --- | --- |
| [最初后端失败](red.log) · [HTTP 逐项对照](http-red.log) · [旧浏览器构建](web-red.log) | 旧版缺少摘要，HTTP 用例补齐对预览成员清单的验证。两个浏览器反例返回了 200，刷新后旧提示也被复现。 |
| [专项测试](targeted.log) | 68 项通过。含 9 项新用例、清单与迁移、JSON 重放、并发冻结、门禁、ANTI-01 和 ANTI-04。具体 `make test PYTEST_ARGS` 见日志首行。专项与全量不相加。 |
| [make arch-check](arch-check.log) | 7 项依赖契约与 7 项边界测试通过，Ruff、mypy 220 个文件、ESLint 通过。 |
| [make openapi](openapi.log) · [结构校验](schema-zero-diff.log) | 两次生成的 OpenAPI 和 TypeScript 文件摘要各自一致。DDL、ORM、迁移和 `PlatformAPort` 零改动。 |
| [make web-verify](web-verify.log) | 类型检查、生产构建、Playwright 78 项通过，含本票 22 项。57 个正向页面原始错误为 0。19 个负向页面各出现 1 条预先声明的资源错误（17 次 409、2 次 404），另有 2 项监听规则测试。应用与意外控制台错误、页面异常、5xx、横向溢出均为 0。162 次控件边界检查无异常。 |
| [make test](test.log) | 1385 项通过，1 项[预期跳过](skip.log)，耗时 1440.64 秒。未启用 `BWD_RUN_LIVE_ICODE_SMOKE=1`，没有调用真实 iCode。 |
| [make demo 和 make demo-reset](demo-smoke.log) | 默认 macOS Git 入口，快速模式连续 3 个批次均通过。每批 31 对、62 次执行，分别用时 2277、2053、2122 毫秒。 |

浏览器按计划复核、并发复核、原有菜单 ④、其他页面分组初始化独立服务。负向页面按方法、完整 URL、状态码逐条匹配预先声明的真实 fetch 失败及 Chromium 资源日志。无业务响应改写。每组均核对临时资源清理。后端按工单指定串行 `make test`，使用 Xcode 同版本 Git，运行前取消设置 `PYTEST_ARGS`、`PYTEST_ADDOPTS`、`PYTEST_PLUGINS`、`PYTHONWARNINGS`。

全栈演示沿用[原脚本](../demo-smoke.py)，单独使用默认 Git 入口。演示通过顶栏注入平台 A 超时和查询失败，以种子批次发起发布，核实原版本后人工补偿并重放。重置后校验初始 5 条发布、版本、摘要、快照和资格。末尾的 `Error 130` 来自校验结束后主动停止前台进程。演示脚本退出码为 0，临时数据库与桶均已清理。上述计时是本机同一演示服务的三次观测。

## 正式截图

[浅色](01-main-light.png) · [深色](02-main-dark.png) · [选样及容量](03-interactive-tag-picker-capacity.png) · [人工确认](04-interactive-pending-manual-confirm.png) · [真实空状态](05-empty-state.png) · [嵌入模式](06-embed-mode.png)
