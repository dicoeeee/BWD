# 11c 发布前跨模块加固

2026-12-13 · `main@7c6d0e7bb1abaac69e8be6f825622b5fc03f2b2d` · `in_review`

六项交付均通过本地验证，等待三方验收。未暂存、未提交，未启动 12。[工单](../../../tasks/11c-pre-release-cross-module-hardening.md) · [状态表](../../../tasks/STATUS.md) · [文件清单](files.txt)

## 验证结果

| 实跑命令 | 结果 | 证据 |
|---|---|---|
| `make test PYTEST_ARGS='tests/ticket11c tests/workbench/test_anti_03_replay.py -vv --tb=short'` | 实现前 23 失败、4 通过、6 条弃用告警。修复后原 27 项全部通过，另补 3 项，共 30 通过、0 告警 | [修复前](red.log) · [修复后](targeted.log) · [逐项比对](regressions.log) |
| 慢锁专项，含 `-W error`，完整命令见日志第一行 | 2 通过，测试注入等待和持有延迟，阈值 1 ms。应用按预期记录 2 条慢锁日志，Python 告警为 0 | [计时字段](lock-telemetry.log) |
| `make arch-check` | 导入契约 7/7、架构测试 7/7，Ruff、mypy 180 个文件和 ESLint 通过 | [架构检查](arch-check.log) |
| `make openapi` × 2 | OpenAPI JSON 与 TypeScript 类型两次生成的 SHA-256 均相同 | [导出记录](openapi.log) |
| `make web-verify` | TypeScript 类型检查及 Vite 构建通过。前端仅更新生成类型 | [Web 检查](web-verify.log) |
| `make test` | **1068 passed, 1 skipped，耗时 1072.05 秒，0 warnings**。跳过项为未启用的 [live iCode 实机烟测](../../../backend/tests/contracts/test_agent_runtime.py)。未屏蔽告警 | [全量测试](test.log) |

## 按场景复核

| 交付 | 实现与可复核结果 | 回归测试 |
|---|---|---|
| 冻结快照 | 逐条比对两臂的 `bwd-kb` 来源。基线错配也使该对候选失去通过资格。单对错配返回 `KB_SNAPSHOT_MISMATCH / INCONCLUSIVE`，有效对数和入口通过数均为 0。未查询、合法 Wiki、Wiki 版本漂移、通用样本越权分别验证 | [快照与门禁](../../../backend/tests/ticket11c/test_snapshot.py) |
| 图谱标题 | 请求按产品和项目收窄身份，按实际 Skill 读取整个合并族的权限。原始节点和边保持不变，授权时显示最终模式标题，越权时仅返回原始锚点。移除 `Result.tuples()` | [权限与多 Skill](../../../backend/tests/ticket11c/test_graph.py) · [ANTI-03 多级合并](../../../backend/tests/workbench/test_anti_03_replay.py) |
| 迟到任务 | 首次入库且 BA 未显式指定 Skill 时，检查入口和主仓范围内所有启用及停用绑定。区间 `(task_finished_at or task_started_at, ba_updated_at]` 内变更触发整页回滚。验证显式补报成功、历史归属不变、区间端点和其他仓不误拦 | [采集与归档](../../../backend/tests/ticket11c/test_collector.py) |
| 增量扫描 | 每个 `RULE_VERSION` 使用独立游标。原样重跑读取对象 0 次。新增、任务与轮次单独更正、规则切换均能重扫。对象读取失败不越过断点，也不阻塞后续任务 | [归档与重试](../../../backend/tests/ticket11c/test_collector.py) |
| 每周抽检 | 默认每 Skill 20 张，设置为 3 时两 Skill 各 3 张。全局上限 3 时为 2+1，正反顺序及重跑队列一致。验证评分保留和 UTC 周切换 | [抽检](../../../backend/tests/ticket11c/test_operations.py) |
| 保留 ID 与锁日志 | 新建 Skill、为 `all` 新建绑定、绑定 ID 为 `all` 均返回 422。存量列表、详情和绑定可读。事务提交与回滚时均能输出一条慢锁 JSON，记录 `lock_name`、`wait_ms`、`hold_ms` 和 `threshold_ms` | [注册与计时](../../../backend/tests/ticket11c/test_operations.py) |

## 边界与运行说明

- 针对基线执行 `git diff --exit-code 7c6d0e7 -- <路径>` 和 `git status --porcelain=v1 --untracked-files=all -- <路径>`。数据库契约、ORM、Alembic、KB 域、Platform A 端口及发布域均为零改动。[数据库](schema-zero-diff.log) · [KB](kb-zero-diff.log) · [Platform A](platform-a-zero-diff.log) · [发布域](release-zero-diff.log)
- [源码行数](source-lines.log) 包含新增未跟踪文件在内的 22 个手写源码和测试文件，最大 350 行。自动生成的 OpenAPI 和前端类型单独核对。数据库结构未变，无迁移。工作区原有的 `.archify/`、HTML 和 textClipping 未纳入本票。
- 归档扫描在 PostgreSQL 16 内汇总任务与轮次的行版本，按 `evaluation.scan_archived:<RULE_VERSION>` 保存事务水位。未提交写入和失败项会限制水位，`ahead` 暂记水位之后已成功处理的行版本，避免重读。补测覆盖早开晚交事务、断点存在时后续任务的更正，以及跨周保留人工评分。增量保证针对对象读取，数据库仍需检查行版本。逻辑迁库若重写事务 ID，需重新建立扫描水位。
- [配置](../../../.env.example) 中 `BWD_WEEKLY_AUDIT_CAP` 最小 1，`BWD_WEEKLY_AUDIT_CAP_MODE` 默认 `per_skill`。选择 `global` 后按轮次优先分配，同轮高风险优先，以 Skill ID 和稳定哈希打破平局。已评分与已归档的抽检记录占用原名额。若调整预算时保留记录已多于新上限，不删除历史评分，也不追加抽样。锁保持完整，等待或持有任一时长超过 `BWD_WORKBENCH_LOCK_WARN_MS` 时在外层事务结束记录告警，默认阈值 5000 ms。Context7 查询不可用，事务结束事件按本地安装的 SQLAlchemy 源码文档核对，提交和回滚均已实测。
