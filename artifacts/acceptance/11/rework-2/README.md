# 工单 11 · 第 2 轮收口返工

本轮接续 `main@4691a70` 的未提交工作区。专项使用隔离 PostgreSQL、临时 Git 仓与真实 FastAPI 路由。回环 HTTP 采集另使用一次性种子库和独立 MinIO 桶。[本轮改动清单](./files.txt) · [零改表证明](./schema-zero-diff.log) · [手写文件行数](./source-lines.log)

## 五项复验结果

| 审查项 | 验证结果 |
| --- | --- |
| 合并家族的状态联动 | 两个模式各自建单，软合并后驳回一份，或将一份改稿送入 `s8a_blocked`。两种情况下，已通过 S8b 的兄弟提案均让保留模式维持 `proposed`。以候选快照建立已完成的测试发布记录，调用 `mark_released` 后读回 `released_observing`。回滚到阻断状态时，另有待审提案也能维持 `proposed`。[驳回路径](./family-reject.json) · [改稿阻断路径](./family-edit.json) |
| 周流水线回放 | 在源模式上创建提案，沿 `one → two → middle` 两次软合并后，真实 S8b 候选进入标准批次，旧、新各执行 1 次，Gate 返回 `BLOCK / TARGET_NO_GAIN`。还有待审兄弟时，保留模式是 `proposed`。驳回最后一份有效提案后回到 `persistent`。重新置为 `proposed` 再跑周任务，仍能从源提案追到该 BLOCK。已验证兄弟的 `PASS`、后续 `BLOCK`、重试 `PENDING_REVIEW` 及探索批次隔离，另由已落库的历史批次夹具验证。无提案的手工 `proposed` 模式在重复运行后保持原状态。[S8b、批次、周流水线与模式回读](./family-gate.json) · [家族回归](../../../../backend/tests/workbench/test_round2_families.py) |
| 通用 S8a 缓存 | 只移动已验证企业配置引用，第二份提案记录新的企业提交，复用首份完整通用回执，并顺利获批。仪表计数显示，两轮 S8a 合计执行 1 次完整套件，当前候选进入 S8b 后累计 2 次。旧审批进入 S8b 返回 409。运行配置或跳过清单不同会令审批证明失效。企业 Policy 不合法时，即使通用缓存命中，提案仍进入 `s8a_blocked`。[基线、缓存字段与审批请求](./generic-cache.json) · [缓存命中后的企业校验](./cached-invalid-enterprise.json) |
| 多入口声明与 MR 约束 | 同列 `mr_pipeline`、`local_compile`、`local_log_download` 的中性 reference 通过 S8a、审批与 S8b，并从候选 Git 提交读回原文。测试覆盖中英文列表、带否定的说明、明确限定 MR 的文案与脚本退出分支，同时检查有本地默认值的可选变量和缺值即退出的强依赖。[完整请求链](./neutral-entries.json) · [扫描边界](../../../../backend/tests/workbench/test_round2_skill_profile.py) |
| 项目 Profile 有效策略 | 对变更前后的根与项目分类逐一解析有效处置和路由。新建项目说明、增加或删除等效继承条目均得到 `modifies_profile_disposition=false`、`risk_level=medium` 和空迁移清单。仅修改有效路由时得到高风险。与低风险指南一同提交时，等效项目 Profile 仍是中风险。[建单、审批与最终迁移清单](./inherited-project-profile.json) |

`s8a_blocked` 继续参与 S7 的跨周去重。模式是否维持 `proposed`，则取决于整个家族中是否还有可继续评审、合并或发布的提案。已发布观察与已解决状态沿用既有观察流程。

## 命令与证据

| 检查 | 结果 |
| --- | --- |
| 修复前的专项 | 首批 29 条中 17 条失败、12 条对照通过。后续补验分别记录了语句范围、否定与限定用语、可选环境变量、混合提案风险和周重跑恢复的红灯。[首批 red.log](./red.log) · [语句范围](./red-statement.log) · [中英限定用语](./red-wording.log) · [入口上下文](./red-entry-context.log) · [多文件风险](./red-mixed-profile.log) · [状态回放](./red-family-replay.log) |
| 本轮专项 | 49 条通过。精确命令在日志首行，所有用例保留 pytest 节点名。[最终专项日志](./targeted.log) |
| 既有 harness 契约 | 独立运行 7 条，7 条通过。[harness.log](./harness.log) |
| `make arch-check` | 7 项导入契约、7 条架构测试、Ruff、mypy 和 ESLint 通过。[arch-check.log](./arch-check.log) |
| `make openapi` | 重导出成功，OpenAPI JSON 和 TypeScript 声明与本轮开工时逐字节一致。对签收基线的 46 个既有 HTTP 操作逐项比对一致，工单 11 共新增 7 个操作。[openapi.log](./openapi.log) |
| `make web-verify` | TypeScript 类型检查与 Vite 生产构建通过。[web-verify.log](./web-verify.log) |
| `make test` | 879 条通过，1 条可选 live iCode smoke 跳过。耗时 684.08s (0:11:24)。[全量结果](./test.log) · [可选 live iCode smoke](./skip.log) |
| SQL、ORM、Alembic | 15 份基线文件逐字节一致，结构目录的未跟踪文件检查为空。[schema-zero-diff.log](./schema-zero-diff.log) |

隔离库连续运行两次 `make seed`，经 HTTP 驳回一份演示提案，再运行 `make demo-reset`。四张演示提案恢复，真实候选回执 `s8-0e0c2ec4353f4800bd405a632a8a1534` 在两次种子和重置后保持一致。独立门禁反例以 S8a 回执提交标准批次，得到 409，SQL 回读为 0 份清单、0 次试次。[种子日志](./seed.log) · [周报与重置回读](./seed-report.json) · [S8b 持久化回执](./s8b-receipt.json) · [409 与零试次](./batch-409-zero-trials.json)

在仓库根目录运行 `backend/.venv/bin/python artifacts/acceptance/11/rework-2/capture_seed.py` 可复现隔离种子与回环快照。本轮专项快照由 `targeted.log` 首行命令生成。[采集脚本](./capture_seed.py) · [规格漂移与确认](./spec-review.json) · [重复 ID](./duplicate-case.json) · [评测迁移请求与响应](./policy-migrations.json)
