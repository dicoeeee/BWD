# 工单 19　草案进入正式评审

总工可以在同一提案下比较多轮研判产生的草案，选择一份带入正式评审，也可以继续评审现有方案。实现提交 `870bad6`，前置签收提交 `b870d24`。架构和业务复核均已通过，用户于 2026-12-22 签收验收版本 `5566e0a`。

## 在工作台试用

28418 保留了一条独立的合成案例。第一份草案为所有模块增加 Java 11 验证。总工补充条件后，第二份将范围缩到有 `legacy-compat` 标记的旧模块。两份草案均由 DeepSeek 生成，关联同一条合成失败记录。交付时正式提案保留在 v1，可以亲自体验带入、预检和逐条确认。[对比第二份草案](http://127.0.0.1:28418/workbench?skill_id=ci-self-healing&week_key=2026-W48&tab=draft-review&owner_skill=ci-self-healing&turn_id=1cbedfc4d4a146fe9c5a8ab9e2a1a283) · [查看两份草案](http://127.0.0.1:28418/workbench?skill_id=ci-self-healing&week_key=2026-W48&tab=proposals&owner_skill=ci-self-healing&proposal_id=prop-6c505752b84e40a8af89542bbe19c13e&section=drafts)

1. 打开「方案改动对比」，切换「相对现有方案」「草案对基线」「现有方案对基线」。右侧可核对来源轮次、证据与起草时总工补充的业务约束。
2. 点击「带入正式评审并预检」后可见正式修订号和单项预检回执。重复提交同一轮的相同内容会返回同一修订。需要逐条确认的条款和策略迁移样本仍由审核人确认。
3. 从「正式修订历史」可以查看每一版的 Diff、回执及所选研判轮次。打开已被替代的草案时，页面指明它属于哪一版，以及当前可评审哪一版。缺少起草时版本或文件记录的早期草案只提供历史查阅。

## 验收证据

| 命令 | 最终结果 |
| --- | --- |
| `make db-migrate` | 专用迁移库升级、回退、再升级通过。业务表 29 → 0 → 29，历史评测表 4 → 0 → 4。 |
| `make openapi` | 导出 OpenAPI 并生成前端类型。 |
| `make arch-check` | 7 条分层契约、7 个架构用例、Ruff、严格 mypy（245 个文件）和前端 ESLint 全部通过。 |
| `make test PYTEST_ARGS='--tb=short tests/workbench/test_draft_binding.py tests/workbench/test_draft_permissions.py tests/workbench/test_draft_review.py tests/workbench/test_discussions.py tests/workbench/test_discussion_sources.py tests/workbench/test_s8_review.py'` | 23 项通过，涵盖新草案流程与原有审批。 |
| `make test-parallel` | 6 个 worker 共执行 1423 项，每项恰好一次。1422 项通过，1 项条件跳过，0 警告，资源清理已逐项核对。 |
| `make web-verify` | 四组执行 3、7、12、72 项，共 94 项通过，测试库和对象存储均完成清理。六张正式截图来自正向场景。 |
| `BWD_DISCUSSION_MODE=icode BWD_DISCUSSION_MODEL=2f4c7416be3a make draft-live-verify` | 实际启动 iCode 与 DeepSeek，在一次新建和两次续接后，把草案写入正式 v2。S8a 回执 `s8-465cca398dce4ebda84dec64541ceecc` 通过，重复提交返回同一修订。 |

后端唯一条件跳过为 `tests/contracts/test_agent_runtime.py::test_live_icode_zero_business_data`，该可选冒烟需设置 `BWD_RUN_LIVE_ICODE_SMOKE=1`。本票另行实跑上述 DeepSeek 专项。开发期运行 `make test-affected BASE_REF=b870d24` 时，迁移、契约、模型与 Makefile 触发全量回退。最终签收使用6 个 worker 的最终全量报告。[最终测试计数与原始报告目录](verification.json) · [真实模型、来源轮次、文件差异和预检记录](live-review.json)

浏览器正向场景原始控制台错误为 0。所有场景的应用及意外控制台错误、未捕获异常、HTTP 5xx、横向溢出均为 0。工单 19 的负向场景匹配一次预先声明的真实 409，错误提示指明新条件，刷新后能查看旧稿并回到原讨论。原演示提案和新增的合成试用入口还经过独立 Chrome 实查。

## 独立复核

| 返工 | 发现与结果 |
| --- | --- |
| 第一轮 | 正式页展示本轮 Agent 理由、人工约束及引用，原提交理由单独标注。旧版入口明确当前修订；按正式提案筛选草案。知识更新、权限撤销、预检期间基线变化和混合历史审批均有回归用例。 |
| 第二轮 | 同一事项合并后，从旧问题起草、再从正式提案补充条件，过期版本会被阻止采纳和送入 S8b。重新起草能带入新条件并在同一提案生成下一修订，实际执行了条款确认。架构与业务分别复核通过。 |

## 六张正式截图

[浅色](01-main-light.png) · [深色](02-main-dark.png) · [现有方案与基线](03-interactive-comparison.png) · [新修订与预检回执](04-interactive-receipt.png) · [真实空态](05-empty-state.png) · [嵌入态](06-embed-mode.png)
