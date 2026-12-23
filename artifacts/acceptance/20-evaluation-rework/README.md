# 工单 20　评测失败后返工

总工可以从工作台的改进事项打开评测报告，核对候选具体漏跑了什么，再决定补证重评，或把相关提案退回原事项。实现提交 `8e19105`，前置签收提交 `5c6b6de`。架构和业务复核通过，用户于 2026-12-22 签收验收版本 `56a7d1e`。

## 在工作台试用

28418 的独立 worktree 保留了两个合成的构建插件案例。打开「Skill 演进工作台」，选择本地演示 Skill 和 2026-W48，可以从两条事项各自的主操作进入。也可以直接打开下表的报告。[打开改进清单](http://127.0.0.1:28418/workbench?skill_id=ci-self-healing-local&week_key=2026-W48)

| 报告 | 可以亲自核对的操作 |
| --- | --- |
| [必过样本漏跑集成测试](http://127.0.0.1:28418/evaluation?skill_id=ci-self-healing-local&tab=gate&batch_run_id=demo-20-plugin-block) | 从「查看失败样本」进入。候选只执行 1 项测试，基线执行 2 项。「退回修改」可勾选失败样本及需要改的提案，填写原因。提交后，点击「回到研判」，可以带着该次运行的证据追问 Agent。 |
| [候选缺少执行回执](http://127.0.0.1:28418/evaluation?skill_id=ci-self-healing-local&tab=gate&batch_run_id=demo-20-plugin-missing) | 从「查看评测报告」进入，核对所缺回执。材料补齐后点击「重新评测同一候选」，新批次沿用候选、数据集和原计划。「查看上次评测」可以回到旧报告。 |

退回的提案在原周、原事项中继续修改。新修订依次经过单项预检（S8a）、人工采纳、合并验证（S8b）和标准对比评测。同一候选中其余提案保留原采纳记录。旧报告、验证回执和退回说明留在历史记录里。已退回的候选退出新的评测和发布。历史候选缺少可核对的修订或采纳记录时，页面说明原因并提供查阅。两个试用报告在交付时均保留第一次处理的入口。

## 实际执行的返工案例

合成仓里有一项构建插件改动和另一项独立提案。旧候选按其标签里的规则只运行单元测试，漏掉了读取已打包插件的必过集成测试。宿主执行所得的回执记录 1/2 项，标准评测据此判为 `BLOCK`。

审核人只退回构建插件提案，用真实 iCode 和 DeepSeek 追问候选与基线差异，续接同一会话起草修订。第二轮按审核人给定的验证规则修改一份合成文件。该草案回到同一周的 v2，取得新的 S8a 和 S8b 回执。新候选实际执行了两项测试，标准评测判为 `PASS`。原报告仍为 `BLOCK`，另一项提案的采纳记录可复用。合成仓、用户操作和评测宿主用于本地联调，模型调用、文件差异和两次执行均有记录。[查看两次回执、会话续接、样本引用和 Diff](live-rework.json)

## 验收

| 命令 | 结果 |
| --- | --- |
| `make db-migrate` | 专用数据库升级、回退、再升级通过。业务表 29 → 0 → 29，历史评测表 4 → 0 → 4。 |
| `make openapi` | 导出 OpenAPI，并生成前端 API 类型。 |
| `make arch-check` | 7 条分层契约、7 个架构测试、Ruff、严格 mypy（251 个文件）和前端 ESLint 全部通过。 |
| `make test PYTEST_ARGS='--tb=short tests/workbench/test_candidate_rework.py tests/workbench/test_candidate_return_races.py tests/workbench/test_improvements.py tests/db/test_schema.py tests/release/test_release_lock_order.py'` | 22 项通过，覆盖重评、同周修订、发布竞争、部分派发重放、归档与材料权限。 |
| `make test-parallel` | 1432 通过，1 项条件跳过，0 警告。6 个 worker 与收集清单逐项比对，每项执行一次，资源清理通过。 |
| `make web-verify` | 五组共 97 项通过。正向场景及六张截图原始控制台错误为 0，所有场景的应用及意外控制台错误、未捕获异常、HTTP 5xx 和横向溢出均为 0。 |
| `BWD_DISCUSSION_MODE=icode BWD_DISCUSSION_MODEL=2f4c7416be3a make rework-live-verify` | 1 项通过。使用 `huoshan-ds-v4.1-flash-volc` 新建、续接两轮，完成从旧候选退回到新候选通过的完整流程。 |

唯一条件跳过的是可选 iCode 冒烟 `tests/contracts/test_agent_runtime.py::test_live_icode_zero_business_data`，启用开关为 `BWD_RUN_LIVE_ICODE_SMOKE=1`。本票另行执行了表中的真实模型专项。浏览器负例在另一个窗口先行退回后提交旧表单，精确匹配一次 409 及 Chromium 对应资源日志，刷新后可查先前退回说明。开发期的 `make test-affected BASE_REF=5c6b6de` 因迁移、模型、选测映射和契约变更触发全量回退，进行中的代码修改使该次运行失败。最终验收使用固定版本的并行全量报告。[测试计数、报告路径和负例](verification.json)

## 独立复核

| 角色 | 首轮发现与复验结果 |
| --- | --- |
| 架构 | 核对归档 Skill 的写入限制、关联提案撤权后的退回说明、混合报告中缺证记录的选择、部分派发后候选退回的重放。四个独立反例通过，并核实退回与发布的并发互斥。 |
| 业务 | 从首页按状态进入准确的失败或缺证报告，独立打开已退回提案可查旧候选和报告，修订前采纳按钮禁用。两条隔离探针核对旧链接和混合证据，实际 Chrome 核对 28418 的两个待处理示例和精确失败执行的定位。待人工复核、执行中两种状态的回跳另用浏览器模拟响应核对。 |

## 主要改动

| 位置 | 用途 |
| --- | --- |
| [评测后的处理](../../../web/src/features/evaluation/CandidateRework.tsx)、[改进清单](../../../web/src/features/workbench/Improvements.tsx) | 从事项进入对应报告，选择证据、相关提案和退回原因，回到研判或重评。 |
| [评测与返工协调](../../../backend/src/bwd/apps/candidate_rework.py)、[候选退回](../../../backend/src/bwd/domains/workbench/_internal/candidate_returns.py) | 核对资格和回执，按所选提案修订，保留旧批次并防止旧候选再次发布。 |
| [数据库迁移](../../../backend/alembic/versions/0006_candidate_rework.py)、[HTTP 契约](../../../contracts/api.md) | 存储退回材料、原始评测执行及重评关系，提供同一出处的工作台、评测和发布状态。 |

[浅色报告](01-main-light.png) · [深色报告](02-main-dark.png) · [选择提案与失败样本](03-interactive-selection.png) · [退回后的研判入口](04-interactive-return.png) · [真实空态](05-empty-state.png) · [嵌入态](06-embed-mode.png)
