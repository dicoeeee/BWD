# 工单 12 第 1 轮返工验收

2026-12-14 · `main@9a48dfe` · `in_review` · 等待三方复验。保留原工作区，未提交 Git。

本轮 5 类 P1 均有先失败、后通过的回归。发布专项共 **95 passed**，其中本轮新增 33 项。最终六进程全量 **1,318 passed，1 skipped，0 warnings**。仅跳过需要显式启用 `BWD_RUN_LIVE_ICODE_SMOKE=1` 的实机 iCode 烟测。本次验证使用本地 PostgreSQL、Redis、MinIO、Git 和 Platform A Mock，未对接企业平台。

## 复验入口

| 问题 | 本轮实现和观察结果 | 证据 |
|---|---|---|
| 1. 恢复时门禁失效 | 标准发布在 KB 切换前、平台激活前均刷新 Gate，并复核套件、入口、两档 P0 精确版本、S8b、审批、工作台及冻结坐标。两端仍为旧状态时返回 409，记录 failed 并释放锁。已切 KB 时保留现场，暂停等待核实，确认平台仍是旧版后可补偿。平台与 KB 均在目标时只补本地事务，删除评测套件也不会重复上传。 | [缺少套件](json/recheck-pending-suite.json) · [新增入口](json/recheck-pending-entry.json) · [通用 P0](json/recheck-pending-generic.json) · [范围 P0](json/recheck-pending-scoped.json) · [S8b 漂移](json/recheck-pending-s8b.json) · [已切 KB](json/recheck-kb_switched-entry.json) · [平台已生效](json/reconciled-after-drift.json) |
| 2. 工作台拒绝回执 | 预检和持锁发布共用工作台的提案与合并后模式状态判断。persistent 不可接收，预检为 false，POST 409 且两端未切换。平台已激活时，工作台冲突通过数据库保存点撤销本地完成写入，保留线上回执和待决操作。人工完成仍有冲突时 409，保留重试资格，状态修复后确认成功并释放锁。 | [资格](json/pattern-preflight.json) · [拒绝](json/pattern-refused.json) · [部分写入后暂停](json/notification-paused.json) · [人工确认](json/notification-recovered.json) · [模式冲突恢复](json/pattern-drift-recovered.json) · [提案撤回恢复](json/proposal-drift-recovered.json) |
| 3. 发布与审计隔离 | 列表、详情、写操作回读使用同一权限判断。纯 KB 发布保留全局概要。依据 Wiki 产品、快照文件或节点的访问范围校验项目，回滚沿用原发布范围。无权时隐藏回执、提案和自由格式审计详情。有权时仍过滤未授权仓库的 Git 提交信息，包括嵌套审计副本。标准发布通过应用层复用工作台提案可见性。测试比较列表与详情、验证授权回读及原始回执未被改写。 | [Alpha 与 Beta](json/wiki-visibility.json) · [同产品异项目](json/project-visibility.json) · [回滚与工作台权限](targeted.log) |
| 4. 冷启动审批越界 | 对比所有登记仓库的完整 Git 文件树，含新增、删除、未索引文件、关系与词表。已有发布以 expected_old_snapshot_id 为基准。首次发布沿用 Wiki 候选分支的 main 基准。变更集须非空，逐路径核对本批已审批落盘的提交与 blob，未变共享仓库允许保留。冷启动切换前再次复核审批。 | [复用 Alpha 审批改 Beta](json/cold-rejected-beta.json) · [同产品附带文件](json/cold-rejected-alpha.json) · [词表](json/cold-rejected-shared.json) · [首次夹带改动](json/cold-rejected-initial.json) · [审批撤回](json/withdrawn-wiki.json) · [合法后续批次](json/approved-delta.json) |
| 5. needs_review 紧急停用 | 复用 KB 的可检索状态 published 与 needs_review，要求原 ai_access 为 true。仅允许关闭 AI 访问或将状态置为 deprecated。先确认 Beta 在旧快照可读 CASE-0003，再以 Beta 调用五个 HTTP 工具，省略快照参数验证当前线上版本。ls、grep、search 及扩展结果均无目标，read、graph 返回 404。附带正文、关系、词表或提级均被拒绝。 | [关闭 AI](json/needs-review-access.json) · [五工具实测](json/tools-access.json) · [弃用](json/needs-review-deprecated.json) · [弃用后实测](json/tools-deprecated.json) |

## 测试过程

- [首轮红灯](red.log)共 22 failed、6 passed。门禁恢复共 2 个中断点 × 6 种漂移。初次 S8b 用例使用无效配置值，最终用合法但变化的环境字符串验证现行性。分组修复后 [15 项通过](admission.log)和 [20 项通过](scope.log)。[开发架构检查](arch-dev.log)指出集合类型注解缺失，已修正。
- `make test-affected` 在开发状态触发 FULL_FALLBACK。报告列明 5 个全局输入，包括 settings.py、rules.py、test_release_mapping.py、contracts/api.md 和 contracts/api/openapi.json。已有个人文件和归档产生 UNKNOWN_IMPACT 提示。工具的选测提示与 pytest 告警分开统计。[控制台](affected.log) · [报告摘录](affected-report.json) · [核对结果](affected-summary.log) · [逐项](affected-nodes.tsv) · [原始报告与日志](affected-workers.zip)。退出 0，mode=full，status=PASSED，selected=executed=total=1,314，1,313 passed、1 skipped、0 warnings，清理通过。
- 回退后继续补测审批撤回、回滚可见性、真实工作台冲突及线上检索。[扩展红灯](expanded-red.log)有 2 failed、8 passed 和 2 个清理错误。KB HTTP 路由另开了连接池，测试清理器已回收临时库，[播种日志](seed.log)再次核对残留为零。用例复用原 KB 实例后 [10 项通过](expanded-green.log)。继续补测嵌套 Git 回执及提案撤回，[2 项失败、1 项通过](audit-red.log)，修复后并入最终专项。并行执行器和共享夹具均未改动。
- [最终专项](targeted.log)用时 311.00 秒，覆盖 ANTI-04、发布、健康检查、平台契约与增量映射。9 个 HTTP 操作和两个 DI 入口均关联本轮回归。跨域协调仅在 apps 层装配。
- [架构检查](arch-check.log)通过 7 项导入契约、7 项架构测试、Ruff、严格 mypy 219 个文件和 ESLint。[两轮 OpenAPI](openapi.log)经 cmp 逐字节一致，两份产物均与原交接一致。[Web 校验](web-verify.log)通过类型检查与生产构建。本票无页面变动。
- [隔离播种报告](seed-report.json)包含 make db-upgrade、两次 make seed 和 make demo-reset 的实测结果。两次播种和故障后重置的摘要完全相等。363 条业务任务与 1 条归档样例保留。故障注入产生[人工暂停告警](manual-alert.json)。临时数据库、对象存储桶已清理。
- 本轮新增回归与后续修复完成后，最终代码仅执行一次 [make test-parallel](test.log)，耗时 409.26 秒。按收集清单对照每个进程的分配、setup、call、teardown 和终态，1,319 个唯一节点各执行一次，零遗漏、零重复。6 个进程退出 0，测试告警为零，清理均为 verified。[独立复算](parallel-summary.log) · [逐节点明细](parallel-nodes.tsv) · [收集和六进程原始日志](parallel-workers.zip)

## 原工单核心行为复测

- 四种 release_kind 均有实际 HTTP 回执。[标准](json/standard.json) · [冷启动](json/kb_cold_start.json) · [紧急停用](json/kb_emergency_disable.json) · [回滚](json/rollback.json)
- [A 发布](json/publish-A.json) → [B 发布](json/publish-B.json) → [回滚 A 保留 K2](json/interleaved.json) → [线上回读](json/active-after-rollback.json)。[资格预检](json/eligibility.json) · [14 天观察与 KB 混杂事件](json/observation.json)。观察使用带时间戳的本地样本，未等待真实生产流量。
- [正常对照](json/normal.json) · [超时已激活](json/timeout_but_activated.json) · [明确失败](json/explicit_terminal_failure.json) · [旧版无在途](json/timeout_and_old_not_in_flight.json) · [在途](json/timeout_and_in_flight_old.json) · [摘要不符](json/timeout_and_digest_mismatch.json) · [查询失败](json/timeout_and_query_fails.json) · [第三版本](json/timeout_and_third_version.json)
- 人工确认 2×2 核对同向幂等、反向 409 和 GET 等值回读。[完成发布](json/activate-complete_release-readback.json) · [补偿发布](json/activate-rollback_compensate-readback.json) · [完成回滚](json/rollback-complete_release-readback.json) · [补偿回滚](json/rollback-rollback_compensate-readback.json)
- [回执复算](receipts.log) · [全部 JSON](json/) · [命令](commands.log) · [复算脚本](verification-scripts.zip)。脚本原运行目录为仓库下的 `.local_runtime/12/rework-1/`。根目录 seed-report.json 是完整隔离复测，json/seed-report.json 是专项夹具的独立报告。

## 变更与完整性

[本轮 19 个文件](rework-files.txt)按上轮输入哈希比较并包含两份跟踪文档。[本票相对 main 的 42 个文件](files.txt)含未跟踪源码，不含验收归档和无关个人文件。[手写文件行数](source-lines.log)最大 349 行。[双基线零差异](schema-zero-diff.log)覆盖数据库契约、模型、迁移和 PlatformAPort。未运行结构迁移往返，库结构无变化。

[输入哈希](source.sha256)排除最后更新的任务跟踪文档。[全量前检查](pre-parallel.log)和[全量后复核](input-check.log)确认输入未变。[原验收包完整性](parent-integrity.log) · [本轮 SHA256SUMS](SHA256SUMS)。在本目录执行 `shasum -a 256 -c SHA256SUMS` 可复核所有归档文件。
