# 工单 12 发布编排与线上观察验收

2026-12-14 · `main@9a48dfe` · `in_review` · 等待三方验收

本地验收覆盖 FastAPI、PostgreSQL 部分唯一索引、隔离 MinIO、真实 Git 快照与候选 Tag、评测服务 Mock 和跨进程 Platform A Mock。四种发布都使用持久化发布记录。只有终态明确时才完成或补偿，线上状态不明时保留全局锁并告警。未接入企业平台，未提交 Git，未开始工单 13。

[37 项改动清单](files.txt)包含新增文件、受版本控制的修改及两份跟踪文档。验收包单独列在 [SHA256SUMS](SHA256SUMS) 中。[源码计数](source-lines.log)覆盖 30 个手写 Python 文件，最长 349 行。生成的 OpenAPI 和 TypeScript 声明单独做逐字节比对。原有的 `.archify/`、HTML 与 textClipping 均保留。

## 验收结果

| 检查 | 实跑结果 | 证据 |
|---|---|---|
| 最终 `make test-parallel` | 6 个 worker，336.20 秒，1,285 passed，1 skipped，0 warnings。1,286 个节点全部恰好执行一次，清理全部通过 | [控制台](test.log) · [独立复算](parallel-summary.log) · [逐项结果](parallel-nodes.tsv) · [收集与进程原始证据](parallel-workers.zip) |
| 专项 `make test PYTEST_ARGS='…'` | 最终 62 passed，包含 ANTI-04、发布域、健康与端口契约、路由映射 | [首轮红灯](red.log) · [最终专项](targeted.log) |
| `make arch-check` | 导入契约 7/7，架构用例 7/7，Ruff、严格 mypy 218 文件、ESLint 通过 | [架构](arch-check.log) |
| `make openapi` 连续两轮 | 两个文件均逐字节一致。新增 9 个操作，既有路径定义不变，未删除既有组件 | [哈希与 cmp](openapi.log) · [接口差异核对](input-check.log) |
| `make web-verify` | TypeScript 类型检查和 Vite 构建通过 | [前端验证](web-verify.log) |
| 受保护路径 | 对 11a 的 `5a1df2d` 和本票基线两次核查，DDL、ORM、Alembic、PlatformAPort 均零差异，无新增未跟踪文件 | [核查记录](schema-zero-diff.log) |
| 演示数据 | 重复播种、注入查询失败、持锁暂停、重置，三组统计与在线状态一致，隔离库和桶清理通过 | [命令输出](seed.log) · [完整结果](seed-report.json) |

全量唯一跳过项为 `tests/contracts/test_agent_runtime.py::test_live_icode_zero_business_data`，可选真机烟测未设置 `BWD_RUN_LIVE_ICODE_SMOKE=1`。按 AGENTS.md §5.1 和本次明确要求在最终代码上执行一次并行全量。本票没有修改并行执行器、全局共享夹具或资源隔离机制。未变更数据库结构，无需迁移往返。

## 关键路径与可复核回执

[路由契约](../../../contracts/api.md)和[实现入口](../../../backend/src/bwd/domains/release/facade.py)说明请求参数与事务边界。HTTP 文件保存 FastAPI TestClient 实际发出的请求和成功响应。用例各用独立的测试库，跨文件关联以同一用例的 release_id 为准。[回执复核](receipts.log)核对了状态、快照、回读、基线与演示统计。

| 场景 | 判据 | 实际回执 |
|---|---|---|
| 标准发布 | 部分唯一索引先占锁，锁内刷新 Gate，复核当前入口和两档 P0 精确版本、候选尝试、审批、Git 双摘要、线上基线。成功后同一事务更新当前 Skill 的 ref 与工作台 | [标准](json/standard.json) · [已匹配包只切 KB](json/same-package.json) |
| 发布资格 | GET 不改历史门禁。POST 重新检查。已被重试取代的候选试次仍有未决违规时拦截 | [可发布](json/eligibility.json) · [跨 Skill](json/ineligible.json) · [两档 P0 变化](json/changed-p0.json) |
| Wiki 冷启动 | 已抽检通过且 Git 写入完成，按路径校验提交和 blob。首版没有前驱时回滚返回 409 | [冷启动](json/kb_cold_start.json) |
| 紧急停用 | 比较完整 Git 与物化快照，按仓库和节点定位。正文、关系文件、词表的附带改动均拒绝。五个工具在指定快照完成实查 | [停用](json/kb_emergency_disable.json) |
| 纯 KB 回滚 | 零 Platform A 调用。前驱包括实际改变全局 KB 的标准发布 | [回退到冷启动](json/rollback.json) · [回退到标准发布](json/kb-predecessor.json) |
| 交错发布 | A 发布 K1，B 经独立提案、S8b 和评测发布 K2。回滚 A 只恢复 A 的两个 ref。B 的在线版本和全局 K2 不变 | [A](json/publish-A.json) → [B](json/publish-B.json) → [回滚 A](json/interleaved.json) → [在线回读](json/active-after-rollback.json) |
| 崩溃恢复 | 另一进程提交受阻。激活复用 release_id，回滚先查再决定是否重试。工作台写入中断时事务回滚，恢复不重复上传 | [pending](json/pending.json) · [kb_switched](json/kb_switched.json) · [回滚已生效](json/after_rollback.json) · [条件回滚](json/conditional-rollback.json) · [锁内漂移](json/rollback-drift.json) |
| 观察期 | 按任务 release_id 归属。14 天样本含 4 条纳入任务、3 个家族，未查询占比 50%。排除过渡期错配 1 条，窗口外错配告警 1 条。B 改 KB 仅记录混杂事件，同一 Skill 再发布才提前结束 | [14 天观察](json/observation.json) |

### 七种故障与正常对照

| Platform A 返回结果 | BWD 行为 | 快照 |
|---|---|---|
| 正常或超时后查到目标版本及摘要 | 完成发布，保留目标 KB | [正常](json/normal.json) · [超时已生效](json/timeout_but_activated.json) |
| 明确终态失败或超时后查到旧版且无在途切换 | 先解除目标快照，再恢复旧快照，完成补偿才释放锁 | [明确失败](json/explicit_terminal_failure.json) · [确认旧版](json/timeout_and_old_not_in_flight.json) |
| 在途、摘要不符、查询失败、第三版本 | 维持目标 KB 和全局锁，写暂停审计与结构化告警 | [在途](json/timeout_and_in_flight_old.json) · [摘要](json/timeout_and_digest_mismatch.json) · [查询失败](json/timeout_and_query_fails.json) · [第三版本](json/timeout_and_third_version.json) · [告警](manual-alert.json) |

### 人工确认矩阵

仅当查询不可用时接受 reviewer 核实的版本、完整摘要及显式无在途证明。正常查询结果优先。每格均验证同一决策重放、GET 等值回读、反向决策 409。补偿将两端恢复到本次操作前的状态。

| 待决操作 | complete_release | rollback_compensate |
|---|---|---|
| activate | [完成发布](json/activate-complete_release.json) · [回读](json/activate-complete_release-readback.json) | [撤销发布](json/activate-rollback_compensate.json) · [回读](json/activate-rollback_compensate-readback.json) |
| rollback | [完成回滚](json/rollback-complete_release.json) · [回读](json/rollback-complete_release-readback.json) | [撤销回滚](json/rollback-rollback_compensate.json) · [回读](json/rollback-rollback_compensate-readback.json) |

## 测试过程与演示范围

- [首轮红灯](red.log)记录 28 failed、20 passed 和 1 个临时库清理错误。首轮快照固定测试打开了额外的 KB 连接池，清理器在首次删除失败后回收了临时库。测试改为复用夹具连接。初版测试与既有 test_seed.py 重名，已改为 test_release_seed.py。修正后的[增量红灯](affected-red-summary.log)选中 63 项。
- 开发阶段 `make test-affected` 因直接修改 `kernel/settings.py` 和 `tests/affected/rules.py` 两项全局输入触发 FULL_FALLBACK。执行 1,273/1,273，1,272 passed、1 skipped、0 warnings、退出 0。此前已有的未跟踪文件只引发 UNKNOWN_IMPACT。静态选测还提示根夹具与 mock 属性 setter，已改用显式方法和兼容属性。随后补齐守护条件和回归测试，最终验收使用独立并行全量。[控制台](affected.log) · [报告摘录](affected-report.json) · [复算](affected-summary.log) · [逐项](affected-nodes.tsv) · [含完整 report.json 的归档](affected-workers.zip)
- 默认 multi 模式重用 363 条历史任务，rel-002、rel-003、rel-004 分别关联 187、16、160 条。11b 已有的一条归档任务独立保留，所以 multi 总行数为 364。原 legacy 模式的 363 条基线由全量中的 assert_full_demo 校验。rel-001 至 rel-005 是本地演示历史回放，在线接口实跑的四类发布另见上表。demo-gate-09 保持 PENDING_REVIEW，demo-gate-11b 为 PASS，54 次试验，重置后可发布。
- 交错场景为第二个包提供可重复的 Mock 耗时，门禁、宿主核验与双摘要走实际逻辑。观察期使用带确定时间戳的测试任务覆盖 14 天。未等待生产流量。平台 A 控制状态默认随演示 Git 目录隔离，可通过 `BWD_PLATFORM_A_STATE_FILE` 设置独立路径。观察阈值默认 10 个家族，可配置 `BWD_LIVE_OBS_MIN_LINEAGES`。
- 共享 KB 已被后续发布推进时，调用方需传 `kb_compatible=true` 确认兼容，默认保留当前 KB。强制双撤与已知推进冲突时返回 409，锁内意外漂移转人工确认。应用层在同一数据库事务中执行回调，标准发布调用 mark_released，回滚只调用 revert_released。没有新增后台补偿进程。

精确命令见 [commands.log](commands.log)。[验收辅助脚本](verification-scripts.zip)保留本次隔离播种、回执检查及日志复算脚本，原运行位置为仓库下的 `.local_runtime/12/`。[输入哈希](source.sha256)覆盖本票代码、配置和契约，排除最后更新的跟踪文档。全量结束后再次逐文件比对。[验收包校验清单](SHA256SUMS)可在本目录运行 `shasum -a 256 -c SHA256SUMS` 复核。
