# 工单 18　可续接的总工研判

工作台可以从问题或具体方案发起多轮研判。进入方案时，总工能展开当前 Diff 和运行记录，补充业务约束，要求 Agent 比较改法并起草修改。每轮保留当时的依据、目标基线和回复。架构与业务复核均已通过，用户于 2026-12-22 签收验收版本 `a39d101`。实现提交 `6088153`，前置签收提交 `2e922a9`。

## 总工试用入口

打开「与 Agent 研判」，右侧可以勾选当前方案以及 `demo-alpha` 的两轮回执。展开方案可核对 `skills/ci-self-healing/SKILL.md` 中“确认”改为“核对”的原文，再追问这处措辞是否足以解决现场问题。选择「补充人工约束」记录兼容条件，选择「请求修改草案」查看文件差异。需要其他人补材料时，可在「人工处置」登记理由和负责人，改进清单会显示这项决定。当前方案的正式状态为 `NEEDS_SPEC_REVIEW`。[方案评审](http://127.0.0.1:28418/workbench?skill_id=ci-self-healing&tab=proposals&owner_skill=ci-self-healing&proposal_id=demo-11-spec&week_key=2026-W48) · [直接进入研判](http://127.0.0.1:28418/workbench?skill_id=ci-self-healing&tab=discussion&owner_skill=ci-self-healing&proposal_id=demo-11-spec&week_key=2026-W48)

## 实际模型与恢复

在隔离样例库运行 iCode 0.38.0，四条完成回执均记录 `huoshan-ds-v4.1-flash-volc`。第一轮读合成任务的运行证据，第二轮由总工限定带 `legacy-compat` 标记的旧模块必须使用 Java 11。随后终止并重新启动 Celery worker，第三问只要求根据前一轮条件比较两种改法。将返回的补丁实际应用到固定基线后，仅旧模块段落新增条件，其他模块段落逐字一致。第四轮主动断开适配器，移走原工作目录，在浏览器点击「重试本轮」。页面显示从可见记录重建，刷新后仍是四条记录。外部验收只使用合成材料。原演示提案通过只读页面和 API 核对。[逐轮回执、实际草案、worker 进程与浏览器计数](live-acceptance.json)

在已配置对应 iCode 模型的机器，将项目附带的 `BWD-Review` 专用配置安装到 iCode 的用户 Agent 目录，并通过当前进程的 `BWD_DISCUSSION_MODEL` 选择模型 profile。本机只新增了该专用配置。iCode 的全局默认模型仍为 `gpt-6.3-astra`。[专用配置](../../../fixtures/agents/BWD-Review.yaml) · [环境变量](../../../.env.example)

## 验收记录

| 检查 | 最终结果 |
| --- | --- |
| `make openapi` | 导出 OpenAPI，并生成前端 TypeScript 类型。 |
| `make db-migrate` | 专用迁移库完成升级、降级、再次升级，公开表 28 → 0 → 28，历史评测表 4 → 0 → 4。 |
| `make arch-check` | 7 项分层契约、7 项架构测试、Ruff、237 个源文件的严格类型检查和前端 ESLint 通过。 |
| `make test PYTEST_ARGS='-x --tb=short tests/workbench/test_discussion_sources.py tests/workbench/test_discussions.py tests/workbench/test_s7_pipeline.py'` | 14 项通过，覆盖权限、断线人工约束、证据版本、方案 Diff 及 S7 在途处置。 |
| `make test-parallel` | 1411 项通过，1 项按条件跳过。6 个 worker 对 1412 个测试各执行一次，零警告，清理已验证。跳过项是单独的零业务数据 iCode 冒烟，需显式设置 `BWD_RUN_LIVE_ICODE_SMOKE=1`。 |
| `make web-verify` | 类型检查、构建、92 个浏览器场景通过。四个独立测试库和存储桶均验证清理。每个场景的应用异常、意外控制台错误、未捕获异常、HTTP 5xx 和横向溢出均为零。 |
| `BWD_DISCUSSION_MODE=icode BWD_DISCUSSION_MODEL=2f4c7416be3a make discussion-live-verify` | 真实 DeepSeek 的 4 轮、两次续接、一次重建、文件应用和浏览器重试通过。 |

页面回归使用单独的队列和显式标识的离线 Agent，以稳定复验正向与负向场景。正向场景和六张正式截图的原始控制台错误均为零。负例在触发前登记一个真实请求，精确匹配后端 404 或 409 及其对应的 Chromium 原生日志。工单 18 的版本冲突返回 409，页面保留输入，刷新并重发后取得答复。开发阶段的 `make test-affected` 因数据库模型、设置、契约和测试映射等全局变更回退为全量，执行 1404 项。最终代码采用上表的独立全量验收。[机读验收结果与报告目录](verification.json)

## 独立审核

| 回合 | 发现与复验 |
| --- | --- |
| 第一轮返工 | 把人工反证纳入事项版本，修复断线约束、补证负责人、软合并历史、目标目录重新绑定、关联知识的授权与 S7 在途处置。真实验收加入明确的旧模块条件和浏览器重试。 |
| 第二轮返工 | 对实际渲染知识关系的声明文件校验原快照和当前权限。对条款待审方案核对 S8a 已应用的目标、基线与 Diff 摘要，评审前可引用其确切改动。人工核实记录能定位原任务和轮次。 |
| 最终复核 | 架构审核人和独立业务审核人均通过。业务审核人从 28418 原方案进入研判，逐字核对了方案 Diff 与两轮回执。 |

## 六张正式截图

[浅色](01-main-light.png) · [深色](02-main-dark.png) · [人工约束与草案](03-interactive-draft.png) · [补证处置](04-interactive-decision.png) · [真实空态](05-empty-state.png) · [嵌入态](06-embed-mode.png)
