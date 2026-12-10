# 工单 11 · 第 1 轮返工验收

基线为 `main@4691a70`，本轮接续工单 11 的未提交工作区。复验使用本地 PostgreSQL、MinIO、独立 Git 夹具和真实 FastAPI 路由。改动文件、SQL / ORM / Alembic 的逐文件摘要可分别核对。[文件清单](./files.txt) · [零改表证明](./schema-zero-diff.log) · [手写文件行数](./source-lines.log)

## 八项审查意见

| 项目 | 实测结果 |
| --- | --- |
| 企业配置基线 | S8a 和 S8b 记录同一个 `verified_enterprise_commit`。未组装的初始 Skill 使用 `BWD_S8_VERIFIED_ENTERPRISE_REF`（默认 `refs/bwd/seed`）。审批后推入企业 `main` 的新内容未进入候选。另一次运行中，显式验证引用发生移动，合并返回 409。把上一候选 Tag 设为基线后，仅改 `cases.json`，前后候选中的企业指南仍是同一 Git blob。`GET /configs` 给出的企业提交可直接检出该内容。最终包的 Profile、输出规范、Policy 和 3% 字节上限均有独立拦截用例。[浮动分支与实际包内容](./enterprise-pin.json) · [前后候选 Tag](./previous-tag.json) · [最终包专项](../../../../backend/tests/workbench/test_s8_merged_checks.py) |
| isolation 跳过项 | S8a、S8b、缓存复用、审批和回执反查均校验 `check` 与 `isolation` 的跳过项。只在 isolation 引入未获准的用例，S8b 返回 409。历史回执含同类跳过项时，通过列表为空，标准批次返回 409，试次表为 0。允许列表中的同一用例可通过。[S8b 拦截](./isolation-s8b.json) · [列表与评测门禁](./isolation-read-gate.json) |
| Profile 迁移 | 修改父分类 `build` 后，继承它的 `build/dependency` 样本随回执进入标准批次。普通推荐只选 Rust，实际 Java 迁移样本的旧版 1 和新版 2 各执行一次。有独立覆写的子类未被纳入。项目 Profile 同时匹配产品和项目。有来源任务时取归档任务的 `product_id` 和 `project_id`。无来源的维护样本沿用评分元数据的 `project_id`、`project` 或种子的 `module`。来源任务为 `alpha/gateway` 的样本未被 `alpha/core` 的修改选中。首次新增项目 Profile、Policy 均通过。多提案合并后，相同确认落为一条迁移，最终处置与原确认矛盾返回 409。[真实批次与执行记录](./inherited-migration-batch.json) · [去重回执](./merged-profile-consistent.json) · [冲突响应](./merged-profile-overridden.json) |
| 通用 Skill 扫描 | 文件名和扩展名不再决定扫描范围。`.bash`、无后缀脚本和 GB18030 中文文本命中 MR 专属约束均被拦截。带有旧审批的无后缀文件也在 S8b 复检时被拒绝。[扫描与组装用例](../../../../backend/tests/workbench/test_round1_inputs.py) |
| 首个 KB 候选 | 从没有 `kb.compose` 的迁移库开始，先生成含 KB 修改的候选，再生成仅含企业配置的候选。两次 S8b 均通过。第二份快照的 KB 成员对应原始 Git 基线，两份快照 ID 不同。[两次验证与 KB 成员提交](./fresh-kb.json) |
| 模式状态与跨周去重 | 修复 `s8a_blocked`、获批并完成 S8b 后，真实 `mark_released` 将模式转入观察。处于 `released_observing` 或 `resolved` 时，人工建单返回 409，周任务保持提案数为 0。跨两次软合并、跨周重跑后仍只有源提案，合并后的模式也能登记已验证提案的发布。[发布登记](./pattern-release.json) · [观察期](./pattern-released_observing.json) · [已解决](./pattern-resolved.json) · [跨周软合并](./pattern-family.json) |
| 审批 409 原子性 | 附带新 Diff 的审批失败，以及确认规格后复检失败，都返回 409。随后通过 GET 逐字段比对原提案，并核对 S8a 回执行数。两次分别保留原 Diff、状态、备注、确认项和回执 ID。[改稿回滚](./review-rollback-edit.json) · [规格确认回滚](./review-rollback-spec.json) |
| 配置浏览与评测契约 | 企业仓含根 README 和项目普通文件时，受限用户读取配置仍返回 200，结果仅含受支持且获授权的配置。标准批次省略 `rules` 时采用回执的推荐标签，继续纳入 MustPass、跨场景切片及已确认迁移。[配置响应](./configs-visible.json) · [接口契约](../../../../contracts/api.md) |

## 自动化验证

| 检查 | 结果 |
| --- | --- |
| 先红 | 首批 25 条中 24 条失败，允许跳过项的对照通过。后续在修复前独立复现 4 个边界，包括历史缓存审批、软合并后发布登记、组装后超限和多字节文本。[首批摘要](./red.log) · [完整原始输出](./red-full.log.gz) · [回执与状态](./red-followup.log) · [组装与文本](./red-package.log) |
| 专项回归 | 117 条通过，含本轮 29 条专项用例。原有 7 条 harness 契约另外独立运行，7 条通过。[完整命令及测试节点](./targeted.log) · [harness 日志](./harness.log) |
| `make arch-check` | 7 项导入契约、7 条架构测试、Ruff、mypy 和前端 ESLint 均通过。[架构日志](./arch-check.log) |
| `make openapi` | 重新导出与生成成功。本轮 OpenAPI SHA-256 与返工前一致。相对签收基线保留原有 46 个操作，工单 11 新增 7 个操作。[导出和差异核对](./openapi.log) |
| `make web-verify` | TypeScript 类型检查和 Vite 生产构建均通过。[前端日志](./web-verify.log) |
| `make test` | 830 条通过，跳过 1 条显式开关控制的 live iCode smoke。耗时 692.96s (0:11:32)。[全量日志](./test.log) · [可选 live iCode 用例](./skip.log) |

## 演示种子与快照复现

隔离环境连续两次 `make seed` 得到同一份通过的候选回执 `s8-f4908854f55f4f328a64311cede22015`。通过 HTTP 驳回一张演示提案后，`make demo-reset` 恢复了提案，候选 Tag 和回执保持一致。演示库有 363 个任务和 96 个已冻结样本。另一独立库以 S8a 回执提交标准批次，响应为 409，清单与试次均为 0。[种子日志](./seed.log) · [种子请求与响应](./seed-report.json) · [S8b 的持久化四阶段结果](./s8b-receipt.json) · [409 与 SQL 回读](./batch-409-zero-trials.json)

在仓库根目录执行 `backend/.venv/bin/python artifacts/acceptance/11/rework-1/capture_seed.py` 可复现隔离种子、回环 HTTP 及数据库回读。专项日志首行的命令可复现本轮 ASGI 请求与响应。[采集入口](./capture_seed.py) · [规格漂移与确认](./spec-review.json) · [重复用例 ID](./duplicate-case.json) · [策略迁移请求与响应](./policy-migrations.json)
