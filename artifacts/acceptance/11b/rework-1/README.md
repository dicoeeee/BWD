# 11b 第一轮返工验收

基线为 `main@5a1df2d`，工单为 `in_review`。本轮沿用初交工作区。[整票文件清单](files.txt) 与 [手写代码行数](source-lines.log) 以基线为准，最长 349 行。原验收目录保留初交结果。

## 回归与修复

[red.log](red.log) 按运行顺序汇集失败日志，各段首行是实际执行的 pytest 命令。不同轮次存在重跑和补充断言，不能把失败数相加。初版双 Skill 测试在 S8a 被拦，修正测试工程路径后，[dual-red.log](dual-red.log) 单独复现了两臂都返回 1500 秒。[targeted.log](targeted.log) 记录最终 **23 passed**。定向运行在仓库根目录执行下列命令。

```sh
BWD_11B_EVIDENCE="$PWD/artifacts/acceptance/11b/rework-1" make test PYTEST_ARGS='tests/ticket11b/test_rework1.py tests/test_rework1_seed.py -v --tb=short --show-capture=no'
```

| 问题 | 行为与证据 |
|---|---|
| 未批准迁移 | [HTTP 红灯](http-red.log) 中额外迁移原为 200 且产生两条试次。[未确认项](unconfirmed-red.log) 原为 422。现在标准提交省略迁移时继承回执，显式复述时比对完整 ID 集合、确认标记和版本。冲突为 409 且零试次。容量和历史复现测试通过真实 Profile 审批获取迁移回执。 |
| 过期回执 | 新批次复核仓库、目录、声明入口、当前评测提交、密封证据目录摘要、运行配置和允许跳过项。[摘要与提交反例](pins-red.log) 直接构造失配证明。旧批次先执行冻结输入一致性检查，完成和部分派发的重试均保留既有 UUID。 |
| 并发首冻 | 两个线程在选样后暂停提交，另一个请求摘除套件、修改适用语言、归档或加入新 P0。首冻事务持有与注册表写锁互斥的共享锁，重读 Skill 和绑定，在同一 Session 内检查 S8b，并经 EvalServicePort 重查活动 P0 精确版本。[新增 P0 反例](extra-red.log) 和 [单连接池、迁移、幂等及原七条 harness 回归](compat.log) 可复查。跨服务 P0 复核覆盖最后一次读取时已提交的变更，两个数据库之间没有分布式事务。 |
| 历史与归档 | 提案冻结文件授权范围，历史提案可从 S8a 证明恢复仓库和目录。历史 S8b 以自身证明核对包位置和 Tag。当前 Skill、仓库、项目与证据权限仍限制读取。改仓后新旧提案和旧回执可读，旧批次重试 200，用旧回执首冻 409。归档后 approve 和 verify 返回 409，仍可查询和 reject。 |
| 演示数据保护 | 固定提案先锁行核对归属。旧提案须有同事务的对应 S8a、默认 Skill、演示标题、周次和证据。检查固定任务、模式、样本、数据集和批次的来源或所有权。[碰撞及审计红灯](seed-red.log) 和 [旧数据集反例](extra-red.log) 覆盖 reset 前的拒绝，四个遗留提案逐行比较完整 JSON。归档任务使用 no_receipt，测试在重复播种和 reset 前注入旧值 unknown。 |
| 演示 PASS | [审批反例](approval-red.log) 要求 S8b 批准的版本对与冻结清单一致。种子通过企业 Profile 为 build/local-mismatch 增加移交规则，走 S8a、人工审批接口对应的领域方法及 S8b。提交省略迁移，按回执继承 demo-tier-alpha-project v1→v2，原始样本预置耗时分别为 1200、480 秒。旧 demo-gate-09 仍走受限的历史录制入口。 |
| 双 Skill 正向链路 | [真实 HTTP 回执和批次详情](two-natural-passes.json) 中，两项 Skill 各自生成基线和候选 S8b Tag，使用相同 shared-ds-v2。mock 宿主按实际取包摘要匹配派发前配置的 1800 和 900 秒，未在派发后修改数据库。ci-self-healing 共 4 条试次，local-multi 共 8 条，两个门禁均为 PASS。保留原故障注入测试。耗时为本地模拟数据，验证门禁和取包链路，不代表线上加速实测。 |

## 门禁与环境

- [完整 make test](test.log) 最终 **1029 passed, 1 skipped, 9 warnings**，耗时 17 分 33 秒。跳过可选 live iCode 测试，9 条警告均来自 SQLAlchemy Result.tuples() 弃用提示。[宿主故障回归与原 harness](harness.log) 共 8 条通过。宿主用例先完成入口配置再生成 S8b，保留持久化失败回执以及零覆盖、BLOCK 的断言。
- 开发期间发现单连接池复核再次借连接及播种事务等待注册表锁的问题。首冻复用当前 Session，种子先提交审批证明，再由独立事务校验、冻结和派发。最终 [reset 日志](seed-reset.log) 与 [正常播种日志](seed.log) 记录了同一轮验证。

- [架构检查](arch-check.log) 通过，7/7 导入契约、7/7 架构测试，Ruff、mypy 179 文件和 ESLint 均通过。[OpenAPI](openapi.log) 已生成，[Web](web-verify.log) 已完成类型检查与生产构建。
- [重复 seed 与 demo-reset](seed.log) 使用专用 PostgreSQL 测试库、MinIO 临时桶、独立 bare Git 目录，经 Makefile 运行 db-upgrade、seed、seed、demo-reset。三次均读回 105 个冻结样本、54 条试次、相同 UUID、demo-gate-11b PASS、demo-gate-09 PENDING_REVIEW。审计列表与归档任务详情三轮均返回 200。[旧版完整基线](smoke.log)、[同步与 reset](legacy-sync.log)、[历史录制隔离](legacy-seed.log) 另有独立复验。
- [Schema、ORM 和 Alembic](schema-zero-diff.log)、[KB](kb-zero-diff.log)、[Platform A](platform-a-zero-diff.log)、[原 harness 测试](harness-zero-diff.log) 相对基线均为零改动，包含未跟踪文件检查。
