# 11c 第 1 轮返工验收记录

2026-12-13 · `main@7c6d0e7bb1abaac69e8be6f825622b5fc03f2b2d` · `in_review`

本轮处理独立评审的 3 项 P1 和未冻结臂的补充校验。[原交付记录](../README.md)保留。分支和 HEAD 未变，未暂存、未提交，未开启工单 12。[工单](../../../../tasks/11c-pre-release-cross-module-hardening.md) · [状态表](../../../../tasks/STATUS.md) · [文件清单](files.txt)

## 复验结果

| 验证范围 | 修复前 | 修复后 |
|---|---|---|
| [采集执行时间](../../../../backend/tests/ticket11c/test_collector.py) · 5 项 | 无偏移量的执行时间与带时区的绑定时间比较触发 `TypeError` | 起始和结束时间先统一到 UTC，显式偏移量保留原时刻。绑定恰在参考时间时可入库，晚 1 微秒触发 `ConflictError`，任务、轮次与游标均回滚，显式 Skill 补报后正常入库。宿主测试时区为 Honolulu，数据库测试会话为 Tokyo |
| [归档扫描](../../../../backend/tests/ticket11c/test_collector.py) · 2 项 | 同一事务写入 200 条，最后一条连续两次超时。四轮对象读取次数为 `200 → 199 → 199 → 0` | **`200 → 1 → 1 → 0`**。每轮重建扫描服务，逐个比对读取 URI。另测断点存在时，同组已成功记录被改写后能单独重扫 |
| [按 Skill 缩减抽检](../../../../backend/tests/ticket11c/test_operations.py) · 7 项 | 同周已抽 6 张时下调上限，超额未评分卡片仍占名额 | 周任务和单任务重放都核对完整队列。2 张已有人工评分的卡片保留，分别把上限降到 4、2、1，最终保留 4、2、2 张。验证高风险优先、同档顺序稳定、评分及备注不变、其他周及归档名额不变 |
| [未冻结臂来源](../../../../backend/tests/ticket11c/test_snapshot.py) · 4 项 | 未冻结臂的 `bwd-kb` 来源省略快照 ID 或显式传 `null` 时错误放行 | 两臂均返回 `KB_SNAPSHOT_MISMATCH / INCONCLUSIVE`，有效对数及入口通过数均为 0，候选不通过。未查询和非通用 Wiki 路径保留 |

专项命令在仓库根目录运行，修复前后相同。

```sh
TZ=Pacific/Honolulu make test PYTEST_ARGS='tests/ticket11c tests/workbench/test_anti_03_replay.py -vv -s --tb=short'
```

[红灯日志](red.log)为 18 failed、30 passed。[绿灯日志](targeted.log)为 48 passed、0 warnings。[按测试 ID 比对](regressions.log)确认新增 18 项全部转绿，其余 30 项两次均通过，覆盖未提交慢事务、扫描器自身写入、轮次更正、规则版本隔离与原有图谱权限等行为。

| 命令 | 本轮结果 |
|---|---|
| [make arch-check](arch-check.log) | 导入契约 7/7，架构测试 7/7，Ruff、mypy 180 文件、ESLint 通过 |
| [make openapi](openapi.log) | 导出成功，OpenAPI 和前端类型的 SHA-256 均与首次交付一致 |
| [make web-verify](web-verify.log) | TypeScript 类型检查和 Vite 生产构建通过 |
| [make test](test.log) | **1086 passed, 1 skipped, 0 warnings**，耗时 1054.93 秒。唯一跳过项是默认关闭的 [live iCode 实机烟测](../../../../backend/tests/contracts/test_agent_runtime.py)，没有屏蔽告警 |

## 实现与边界

- [采集](../../../../backend/src/bwd/domains/collector/_internal/ingest.py)在写入前统一执行时间，路由使用同一组值，区间仍为 `(task_finished_at or task_started_at, ba_updated_at]`。见 [BA 契约](../../../../contracts/ports.md)。
- [扫描](../../../../backend/src/bwd/domains/evaluation/_internal/archive.py)按查询返回的原始最大行版本分组。组内结果齐备后才根据水位决定保留哪些成功记录。每条任务仍独立提交，分组只暂存当前组的行版本，扫描任务复用已有 `since` 和 `ahead` 游标格式。读取次数通过测试存储端口记录，数据库使用隔离 PostgreSQL。
- [抽检](../../../../backend/src/bwd/domains/workbench/_internal/weekly.py)仅在已占名额超过上限时回收队列内的未评分卡片，先保留高风险，再保留低置信度，同档按周和任务 ID 的稳定哈希排序。已评分数达到或超过预算时保留全部评分且不再新增。未超预算沿用原有补位逻辑。归档 Skill 不参与按 Skill 模式的名额重新分配。
- [评测](../../../../backend/src/bwd/domains/evaluation/_internal/attempts.py)要求每条 BWD 来源都能匹配非空的冻结快照，保留已有安全阻断的优先级。抽检与评测行为见 [HTTP 契约](../../../../contracts/api.md)。
- 相对 `7c6d0e7`，逐路径运行 `git diff --exit-code` 和 `git status --porcelain=v1 --untracked-files=all`，与首次交付文件摘要复核一致。[数据库契约、ORM 和迁移](schema-zero-diff.log) · [KB 域](kb-zero-diff.log) · [Platform A 端口](platform-a-zero-diff.log) · [发布域](release-zero-diff.log)
- [行数核对](source-lines.log)包含 11c 累计改动的 22 个手写源码及测试文件，最长 350 行。生成类型与 JSON 独立核对。本轮无数据库结构改动。工作区原有的 `.archify/`、HTML 和 textClipping 未纳入工单。
