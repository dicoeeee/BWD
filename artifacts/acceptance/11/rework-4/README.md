# 工单 11 · 第 4 轮纯闭环复验

本轮以 `main@4691a70` 上第 3 轮交接的未提交工作区为起点。生产改动集中在 `lifecycle.mark` 的发布登记和 `s8_checks._bare_mr_guard` 的 Shell 退出状态判断。两处差异均已对照开工时的文件 SHA-256。[本轮生产差异](./production.diff) · [文件清单](./files.txt)

## 已解决模式合并后的新发布

专项分别验证了 `resolved → proposed` 和 `proposed → resolved`。旧提案取得真实 S8b 回执，测试用其候选快照建立已完成的标准发布记录，通过工作台回调登记 `R1`。周流水线在两周后将旧模式转为 `resolved`，另一模式持有独立的待发布提案。软合并继承 `R1`，此时重复建单仍返回 409。

`R2` 的标准发布记录拥有新提案，激活时间晚于 `R1`。登记后，新提案变为 `released`，保留模式变为 `released_observing`，绑定 `R2` 和 2026-12-07 00:00 UTC 的观察起点。再调用一次 `R2`、随后重放 `R1`，HTTP 回读始终指向 `R2`。回滚旧发布保留新观察，回滚新发布后模式恢复 `proposed`。缺少旧发布 ID 或观察起点的两组对照仍拒绝登记，提案维持 `s8b_verified`。[已解决模式并入待发布模式](./release-old-to-pending.json) · [待发布模式并入已解决模式](./release-pending-to-old.json)

## 三入口的可选 MR 日志

测试使用系统 `/bin/sh` 运行固定夹具。在 `set -e` 下，`[ "$entry" = mr_pipeline ] && echo "MR diagnostics"` 按入口选择日志，三个入口随后都执行公共校验。S8 复用已有命令分隔符，在比较命令自身判断 `errexit` 是否生效，同时保留整条命令链的末尾退出状态。

| 入口 | 脚本输出，依次列出 | 退出码 |
| --- | --- | --- |
| `mr_pipeline` | `MR diagnostics`、`common` | 0 |
| `local_compile` | `common` | 0 |
| `local_log_download` | `common` | 0 |

整份改动通过 S8a、审批和 S8b。另一次实验把 `set -e` 与条件日志拆成两份独立提案，两份分别获批后再由 S8b 合并。两条路径都从通过回执取得候选 Tag，解析提交号，逐字节核对打包脚本。专项另覆盖启用 `errexit` 的独立谓词、`&&` 右侧必需谓词、末尾 `&&` 和 `exit $?` 传递失败状态。[单份提案、三入口实跑与回执](./optional-log-single.json) · [独立审批后合并与回执](./optional-log-merged.json)

## 验证命令与结果

| 检查 | 结果 |
| --- | --- |
| 修复前专项 | 4 条失败、6 条对照通过。两个方向的新发布登记均抛出 `ConflictError`。整份日志脚本建单得到 `s8a_blocked`，分开审批后的 S8b 合并返回 409。[red.log](./red.log) |
| 修复后专项 | 10 条通过。精确命令在日志首行，可复现本轮四份专项请求与响应快照。[targeted.log](./targeted.log) · [专项用例](../../../../backend/tests/workbench/test_round4_closed_loop.py) |
| 既有观察、去重、回滚与 MR 约束 | 定向选中 73 条，全部通过，含末尾 `test`、`[ ]`、`[[ ]]` 在两阶段的拦截。[compatibility.log](./compatibility.log) |
| 原有 harness 契约 | 7/7 通过。[harness.log](./harness.log) |
| `make arch-check` | 7 项导入契约、7 条架构测试、Ruff、mypy 与 ESLint 通过。[arch-check.log](./arch-check.log) |
| `make openapi` | 两份生成文件与本轮开工时逐字节一致。对签收基线的 46 个原有操作比对一致，另有工单 11 新增的 7 个操作。[openapi.log](./openapi.log) |
| `make web-verify` | TypeScript 类型检查和 Vite 生产构建通过。[web-verify.log](./web-verify.log) |
| `make test` | 913 条通过，1 条可选 live iCode smoke 按环境开关跳过，耗时 778.12 秒。[全量测试](./test.log) · [跳过原因](./skip.log) |
| SQL、ORM、Alembic | 15 份文件与基线逐字节一致，结构目录未跟踪文件数为 0。[零改表证明](./schema-zero-diff.log) · [手写文件行数](./source-lines.log) |

中间一次验证把 Tag 名直接传给只接受提交号的 `read_tree`。修正测试后，读回会先解析 `refs/tags/<candidate_tag>`，断言它与回执中的 `candidate_commit` 一致，再核对文件内容。[中间回读日志](./tag-readback.log)

## 隔离种子与标准评测

在独立数据库、MinIO 桶及临时 Git 仓中运行两次 `make seed`，驳回一份演示提案后执行 `make demo-reset`。四份提案恢复，真实 S8b 回执 `s8-8d8e34b55bc04523aecd51895a315819` 在两次种子与重置后保持一致。复现命令为 `backend/.venv/bin/python artifacts/acceptance/11/rework-4/capture_seed.py`。[种子日志](./seed.log) · [周报、重置与门禁回读](./seed-report.json) · [S8b 持久化回执](./s8b-receipt.json)

回环 HTTP 快照覆盖规格漂移确认、重复 ID 拦截及已确认策略迁移的旧、新各 1 次标准评测。以 S8a 回执提交标准批次返回 409，请求前后均为 0 份批次清单、0 次试次。[规格漂移](./spec-review.json) · [重复 ID](./duplicate-case.json) · [策略迁移与评测请求](./policy-migrations.json) · [409 与零试次](./batch-409-zero-trials.json)

工单 11 与跟踪表保持 `in_review`，等待纯闭环复验。BWD 工作区基线为 `main@4691a70`，本轮未创建提交。
