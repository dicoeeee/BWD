# 工单 11 · 第 3 轮收口复验

基于 `main@4691a70` 的第 2 轮未提交工作区，本轮修改了通用 Skill 的 Shell 判断、软合并的发布观察绑定和多文件企业提案的风险判定。专项通过真实 FastAPI 路由、临时 Git 仓和隔离 PostgreSQL 验证。发布登记与回滚使用工单 10 已交付的工作台回调。[本轮改动清单](./files.txt) · [数据库结构对照](./schema-zero-diff.log)

## 三项审查意见

| 审查项 | 可复验结果 |
| --- | --- |
| 通用 Skill 仅允许 MR 的脚本 | 无后缀脚本分别用 `test`、`[ ]`、`[[ ]]` 将 MR 比较结果作为退出状态。三次建单均得到 `s8a_blocked`。为独立验证 S8b，测试对同一 Diff 另建一单，仅在生成旧审批时替换 S8a 扫描函数。恢复扫描后，三份旧审批的合并请求均返回 409，对应通过回执列表为空。中性多入口文档、可走本地入口的分支和替代条件均可通过，测试从候选提交读回双分支脚本。[test](./mr-guard-test.json) · [单中括号](./mr-guard-bracket.json) · [双中括号](./mr-guard-double-bracket.json) · [双分支通过](./shell-local-branch.json) |
| 软合并后的发布观察 | 用真实 S8b 候选快照创建已完成的标准发布夹具，调用 `mark_released`。在 `released_observing` 和 `resolved` 两种起点，沿 `source → middle → target` 软合并后，状态、发布 ID、观察起点保持一致。重放原发布回调成功。手工重复建单返回 409，周任务遇到归属该家族的新样本也维持原提案数。经过两周，保留模式为 `resolved`。回滚两次后保留模式为 `proposed`，原提案恢复 `approved`，中间模式上的同一发布绑定也已清除。另有不同发布时间的双向对照，覆盖保留较新观察、回滚旧发布及回滚后重放软合并。[观察中合并](./merged-released_observing.json) · [已解决后合并](./merged-resolved.json) · [时间顺序与回调回归](../../../../backend/tests/workbench/test_round3_observation.py) |
| Policy 与案例指南的混合提案 | 对同一份 Diff 交换两条 `target_files` 的顺序。两次请求的 Diff 摘要一致。增加禁修规则时均返回 `medium`，移除禁修规则时均返回 `high`。[新增禁修规则](./policy-guide-add.json) · [放宽禁修规则](./policy-guide-remove.json) |

## 红绿回归与仓库检查

| 命令或检查 | 实跑结果 |
| --- | --- |
| 修复前的专项 | 首批 13 条，7 条失败、6 条对照通过。修改实现前另跑了带当周家族样本的观察回放和 Shell 命令上下文，8 条失败、4 条通过。迭代中又分别复现了回滚后重放合并与中性代码示例（2 条失败），以及退出状态传递与本地提前返回（2 条失败）。这些批次含重复用例。各日志首行记录精确命令。[首次红灯](./red.log) · [命令与观察上下文](./red-context.log) · [回滚与中性示例](./red-replay-reference.log) · [退出状态与本地提前返回](./red-exit-status.log) |
| 第 3 轮专项 | 24 条通过，含 S8a 和 S8b 的独立反例。日志首行命令会重建本轮专项请求快照。[targeted.log](./targeted.log) |
| 原有 harness 契约 | 独立运行全部 7 条，7 条通过。[harness.log](./harness.log) |
| `make arch-check` | 7 项导入契约、7 条架构测试、Ruff、mypy 和 ESLint 通过。[arch-check.log](./arch-check.log) |
| `make openapi` | OpenAPI 和 TypeScript 声明与本轮开工时逐字节一致。对签收基线复核了全部 46 个既有 HTTP 操作和工单 11 的 7 个新增操作。[openapi.log](./openapi.log) |
| `make web-verify` | TypeScript 类型检查与 Vite 生产构建通过。[web-verify.log](./web-verify.log) |
| `make test` | 903 条通过，1 条可选 live iCode smoke 按环境开关跳过。耗时 796.97 秒。[全量日志](./test.log) · [跳过原因](./skip.log) |
| SQL、ORM、Alembic | 与 `4691a70` 逐字节比对 15 份文件，结构目录未跟踪文件数为 0。[零改表证明](./schema-zero-diff.log) · [手写文件行数](./source-lines.log) |

## 种子与评测门禁

使用独立数据库、MinIO 桶及临时 Git 仓，连续运行两次 `make seed`，人工驳回一份种子提案后运行 `make demo-reset`。四份提案恢复，真实候选回执 `s8-e2e8ddc3fc0145d9bcb74ee24c8196aa` 在两次种子与重置后保持一致。复现命令为 `backend/.venv/bin/python artifacts/acceptance/11/rework-3/capture_seed.py`。[种子日志](./seed.log) · [周报与重置回读](./seed-report.json) · [S8b 回执与持久化内容](./s8b-receipt.json)

回环 HTTP 请求记录了规格漂移确认、重复 ID、Profile 迁移及标准批次。真实 S8b 回执进入标准批次执行旧、新各 1 次。改用 S8a 回执后返回 409，数据库回读仍为 0 份清单、0 次试次。[规格漂移](./spec-review.json) · [重复 ID](./duplicate-case.json) · [评测迁移](./policy-migrations.json) · [409 与零试次](./batch-409-zero-trials.json)

工单 11 与跟踪表均为 `in_review`，等待收口复验。交接基线为 `main@4691a70`，本轮未创建 Git 提交。
