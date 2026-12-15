# 工单 12 第 3 轮追补复验

2026-12-15 · `main@e1f263a` · `in_review` · 等待复验签收，未提交 Git。

本轮只处理两项发布 P1 和一项观察 P2。首轮新增 16 项回归，修复前 15 项失败，1 项保护用例通过。修复后 16 项通过。随后补充两项边界测试。发布专项 **119 passed**，最终后端全量 **1,347 passed、1 skipped、0 warnings**。

## 复验重点

| 场景 | 复验结论 | 本轮 HTTP 回执 |
|---|---|---|
| 换企业仓后人工确认 | 改仓后拒绝写回并保留原决策机会。恢复原仓后完成 | [修复前误放行](red-json/repository-new-enterprise-refused.json) · [修复后 409](json/repository-new-enterprise-refused.json) · [恢复后完成](json/repository-new-enterprise-restored.json) |
| 分层改为单仓 | 原企业基线字段为空时也能识别形态变化。恢复流程暂停，未触发数据库约束 | [暂停](json/repository-standalone-resume.json) · [恢复后完成](json/repository-standalone-restored.json) · [仅移除套件](json/reconciled-after-drift.json) |
| 回滚期间换仓 | 起点冲突不调用平台。在平台返回后、写回前换仓会撤销本次本地完成事务，保留已生效的线上回执 | [起点冲突](json/repository-before-rollback.json) · [写回前冲突](json/repository-after-platform.json) · [恢复后完成](json/restored-after-platform.json) |
| 正向发布遇到平台繁忙 | 两端仍在起点且尚未上传时返回 409，记录 failed，清空 pending_operation，允许重新发布 | [修复前持锁](red-json/busy-pending.json) · [两次查询与 409](json/busy-pending.json) · [失败审计](json/pending-busy.json) · [恢复路径](json/resume-busy.json) |
| 线上状态未明 | KB 已切换、回滚起点异常、上传后丢失结果时仍持锁待人工确认 | [已切 KB](json/busy-kb_switched.json) · [回滚起点](json/rollback-drift.json) · [只发 Skill 时上传中断](json/busy-interrupted-upload.json) |
| 观察窗口 | 即使发布暂停，也按 KB 实际切换时间更新任务预期快照与 ±30 分钟过渡窗。同一 Skill 的下一次生效才会提前截断 | [暂停](json/timeline-PENDING_MANUAL_CONFIRM.json) · [延后完成](json/timeline-completed.json) · [同 Skill 截断](json/timeline-same-skill.json) |
| 补偿与权限 | 自动、人工补偿都披露切换和回退，无权限时两个 release_id 都隐藏。只有补偿标记、从未切换时不生成事件 | [自动](json/timeline-rolled_back_auto.json) · [人工](json/timeline-rolled_back_manual.json) · [脱敏](json/alpha-rolled_back_manual.json) · [未切换](json/no-switch.json) |

### 数据口径与兼容性

- `skill_repository` 在验证 S8b 后冻结源仓、Skill 目录、企业仓及分层标记。回滚继承被撤发布的身份，前驱已记录身份时还须一致。最终在 Skill 行锁下重新读取并比较。评测套件仍由剩余切换的准入检查负责。
- 旧前驱只有 refs 时，仍需与被撤发布冻结的原基线相等。若被撤发布本身缺少身份，回滚在占锁前返回 409。旧的在途记录缺少身份也不能自动写回。本轮未迁移历史数据。
- 对仅更新 Skill 的中断发布，pending 本身无法证明未上传。若恢复时平台仍在切换，继续持锁。需要切换 KB 的发布在 pending 且 KB 仍旧时，可以排除上传已发生。
- 用固定日期在测试库提交观察样本，通过真实 HTTP 路由读取。事件时间优先用 `kb_switch_receipt.switched_at`，其次用 `kb_switched` 审计时间。旧版已完成记录仅在没有上述时间且明确改变 KB 时回退到 `activated_at`。补偿采用与快照回退同事务的 `completed_at`。这些是业务记录时间，未读取数据库底层提交时钟。
- 补偿样本在第 2 天从 K1 切换到 K2，第 4 天退回 K1。7 项任务中，窗口内排除 3 项错配，计入 4 项，仍告警 1 项。第 2 天切换、同一 Skill 第 4 天生效的样本截断至 4 天，保留提前发生的 KB 事件。

## 验收证据

- [基线](baseline.log) · [改动清单](files.txt) · [手写文件行数](source-lines.log) · [双基线保护路径](schema-zero-diff.log) · [命令](commands.log)。原有未跟踪文件未修改。最长 324 行，数据库契约、ORM、迁移、PlatformAPort、前端与生成契约零差异。
- [首次红灯](red.log) · [首轮绿灯](green.log) · [发布专项](targeted.log) · [响应复算](receipts.log) · [演示种子回读](json/seed-report.json)。使用本机隔离 PostgreSQL、MinIO、Git 和 Platform A Mock，未连接企业平台。
- [架构检查](arch-check.log)通过 7 项导入契约、7 项架构测试、Ruff、严格 mypy 219 个文件及 ESLint。[OpenAPI](openapi.log)及 TypeScript 生成物与基线逐字节一致。
- [唯一一次最终全量](test.log)六进程用时 422.33 秒。对照收集结果、分配记录、各阶段日志及 worker 报告，1,348 个节点各执行一次。仅跳过未启用 `BWD_RUN_LIVE_ICODE_SMOKE=1` 的 iCode 实机烟测。收集进程和 6 个工作进程清理均为 verified。[复算结果](parallel-summary.log) · [节点明细](parallel-nodes.tsv) · [原始日志与报告](parallel-workers.zip)。
- [后端文件哈希](backend.sha256)在全量前后核对一致。[复核脚本](verification-scripts.zip)使用仓库下的 `.local_runtime/12/rework-3/` 作为工作目录。在归档目录运行 `shasum -a 256 -c SHA256SUMS` 校验本轮证据。
