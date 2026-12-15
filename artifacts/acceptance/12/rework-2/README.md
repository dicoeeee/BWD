# 工单 12 第 2 轮返工 · 发布完成时的锁顺序

2026-12-14 · `main@9a48dfe` · `in_review` · 等待复验签收，未提交 Git。

本轮仅处理 S8b 与发布完成的锁顺序。新增并发回归 **6 failed → 6 passed**，发布专项 **101 passed**，最终六进程全量 **1,324 passed、1 skipped、0 warnings**。唯一跳过项为未启用 `BWD_RUN_LIVE_ICODE_SMOKE=1` 的实机 iCode 烟测。使用本地 PostgreSQL、Git 与 Platform A Mock，未访问企业平台。

## 修复范围

- [records.py](../../../../backend/src/bwd/domains/release/_internal/records.py) 的共用完成事务先写入回调所需的完成状态并 flush，经现有 apps 回调取得事务级 WORKBENCH_LOCK。回调成功后才获取 bwd:kb:compose，更新 KB 游标和相应 Skill 基线。整个操作仍处于同一保存点。工作台冲突时局部回滚及人工确认机制不变。纯 KB 操作无需工作台写锁。
- [policy.py](../../../../backend/src/bwd/domains/release/_internal/policy.py) 在工作台写锁前查询平台。KB 已在目标时，上传前继续复核当前门禁和提案，读提案时不持工作台写锁。平台调用返回后，完成回调持锁重新校验提案。保持两个同级域相互隔离。
- [并发测试](../../../../backend/tests/release/test_release_lock_order.py) 与 [增量映射](../../../../backend/tests/affected/rules.py) 覆盖发布 HTTP、DI 和相关域代码。对照第 1 轮交接哈希，本轮涉及上述 4 个 Python 文件和 2 份交接文档。[本轮清单](rework-files.txt) · [本票累计清单](files.txt) · [行数](source-lines.log)。本轮最长 341 行，本票累计最长 349 行。

## 真实多连接复现

测试让另一个 Skill 的已审批 KB 提案走真实 S8b 验证。在发布端最后一次平台调用已取得返回值时启动 S8b。其工作台事务持有工作台锁，同步调用独立连接构建 KB 候选。测试在第二条连接申请组合锁前同步两条执行路径，通过观察连接读取 pg_locks 与 pg_blocking_pids。三条业务连接的 PostgreSQL PID 各不相同。

修复前，发布连接持有组合锁并等待工作台，S8b 工作台事务正在等待其 KB 连接返回，KB 连接又等待发布连接。数据库无法看到同步调用形成的依赖。5 例捕获上述循环。另 1 例在正向发布查询平台时提前检出工作台锁。测试只对本次 KB 连接局部设置 2 秒 lock_timeout，用于中断旧实现的等待。生产逻辑无超时或重试兜底。

修复后，发布端等待工作台时未持有组合锁。S8b 完成后，发布连接取得两把锁并完成提交。每例断言两端提案状态、S8b 回执与候选快照、线上 KB 及 kb.compose 游标、发布终态、无残留协调锁及无空闲未结束事务。复测还在取得组合锁时核对两把锁属于同一发布连接。恢复和人工确认均未重放已完成的平台变更。

| 完成路径 | 首次红灯 | 定向绿灯 | 发布专项复测 |
|---|---|---|---|
| 正向发布 | [平台调用持锁](red-json/locks-publish-direct.json) | [通过](green-json/locks-publish-direct.json) | [通过](json/locks-publish-direct.json) |
| Skill + KB 回滚 | [循环](red-json/locks-rollback-direct.json) | [通过](green-json/locks-rollback-direct.json) | [通过](json/locks-rollback-direct.json) |
| 正向 /resume | [循环](red-json/locks-publish-resume.json) | [通过](green-json/locks-publish-resume.json) | [通过](json/locks-publish-resume.json) |
| 回滚 /resume | [循环](red-json/locks-rollback-resume.json) | [通过](green-json/locks-rollback-resume.json) | [通过](json/locks-rollback-resume.json) |
| 正向 manual-confirm | [循环](red-json/locks-publish-manual-confirm.json) | [通过](green-json/locks-publish-manual-confirm.json) | [通过](json/locks-publish-manual-confirm.json) |
| 回滚 manual-confirm | [循环](red-json/locks-rollback-manual-confirm.json) | [通过](green-json/locks-rollback-manual-confirm.json) | [通过](json/locks-rollback-manual-confirm.json) |

[红灯日志](red.log) · [绿灯日志](green.log) · [三组锁图独立核对](lock-verification.log) · [发布专项及真实回执](json/)

## 验收

| 检查 | 结果与证据 |
|---|---|
| 发布专项 | [101 passed](targeted.log)，374.35 秒。含 ANTI-04、完整 release 目录、健康检查、Platform A 契约和增量映射。[本轮专项 seed 报告](seed-report.json) |
| make arch-check | [7 项导入契约、7 项架构测试、Ruff、严格 mypy 219 文件及 ESLint 通过](arch-check.log) |
| make openapi × 2 | [JSON 与 TypeScript 均逐字节一致](openapi.log)，与第 1 轮交接哈希一致。本轮验收范围不含前端或独立演示环境改造。 |
| make test-parallel | [最终代码仅执行一次](test.log)，462.58 秒。收集并执行 1,325 个节点。逐项比对分配与各阶段日志，零遗漏、零重复，收集进程和六个工作进程退出 0，资源清理 verified。[独立复核](parallel-summary.log) · [逐项明细](parallel-nodes.tsv) · [原始报告及日志](parallel-workers.zip) |
| 保护路径与范围 | [双基线零差异](schema-zero-diff.log)覆盖 11a@5a1df2d 和 main@9a48dfe 的 contracts/db、kernel/models、alembic、ports/platform_a.py。并行执行器和共享夹具未变。[上轮验收包校验](prior-integrity.log) |

本轮开发用定向测试及发布专项验证。工作区保留了[已确认触发全量回退的全局输入](../rework-1/affected-report.json)，为避免重复全量，最终仅运行一次 make test-parallel。[命令](commands.log) · [全量前](pre-parallel.log) · [全量后](input-check.log) · [源码哈希](source.sha256) · [核对脚本](verification-scripts.zip)。源码哈希排除最后更新的两份任务跟踪文档。脚本运行位置为仓库内的 `.local_runtime/12/rework-2/`。在本目录运行 `shasum -a 256 -c SHA256SUMS` 复核[本轮清单](SHA256SUMS)。
