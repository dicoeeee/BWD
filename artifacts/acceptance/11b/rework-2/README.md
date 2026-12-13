# 11b 第 2 轮收口验收

基线为 `main@5a1df2d`。当前工作区沿用第一轮交付，状态为 `in_review`，等待三方签收。本轮仅修改三份 S8 基线的首冻校验、固定演示模式归属保护和 ticket11b 测试导入。未覆盖未提交的初交草稿库原地升级。

## 两项 P1

[修复前 7 failed、1 passed](red.log) · [修复后 8 passed](targeted.log)。两次使用相同的专项命令。

```sh
make test PYTEST_ARGS='tests/ticket11b/test_rework2.py tests/test_rework2_patterns.py -vv --tb=short --show-capture=no'
```

| 反例或正例 | 实际验证 |
|---|---|
| 通用源码与企业配置分别漂移 | 测试在独立 bare Git 仓库创建树内容相同、SHA 不同的提交。保持评测提交不变，分别移动 verified_ref 和 verified_enterprise_ref。旧实现返回 200、写清单并派发试次。修复后两种情况均为 409，查询 PostgreSQL 均为 0 清单、0 EvalRun。 |
| 同 SHA 别名与已冻重试 | 每个漂移用例先切换到同 SHA 的别名，新批次成功并产生两条试次。随后更换 SHA，原批次按原请求重试成功，原有两条 UUID 完全相同。 |
| 上版候选与单仓 | S8 运行与首冻复核共用 enterprise_pin。验证上一版已核验候选提供 bundle/enterprise 时，仅改变后备企业 ref 仍可首冻。单仓没有企业提交，联合套件包含 standalone 实际派发与取包校验。 |
| 外部模式碰撞 | 非默认 Skill 与默认 Skill 各执行 seed 和 reset。4 组都使用真实 PAT-DEMO-001 静态字段与指纹，预置关联提案和外部计数。验证指定冲突错误、模式及提案等五张表的 JSON 快照相同、Git 目录未创建、临时对象桶为空。 |
| 历史认领 | 测试通过 git archive 提取 5a1df2d 的 seed 脚本和后端，先创建真实 11a 数据，再运行当前 seed 两次和 reset。旧库原先始终没有模式证明，修复后三次均存在 8 条有效证明。 |

在 seed 写入前锁定 problem_patterns，覆盖尚不存在的固定 ID。当前证明将模式 ID 与行创建时间绑定，默认 Skill 和指纹也须匹配。无证明的历史记录须同时符合整套固定模式、11a 写入时间戳、夹具静态字段及默认 Skill 的 demo-11-candidate 同事务 S8a 证据。状态、频次、优先级可由工作台刷新。新建与认领共用 sync_cursors，reset 原位更新并保留创建时间。旧版基线测试将 8 条证明加入精确游标集合断言。

## 测试收集

原先 ticket11b 测试从裸 conftest 导入工具函数，混合收集时命中了 contracts/conftest.py，触发 [3 个收集错误](collection-red.log)。共享函数已移入 skill_http_helpers.py，conftest.py 只提供 pytest fixtures。两个目录使用相反顺序分别完整运行，结果不累加。

| 命令 | 结果 |
|---|---|
| `make test PYTEST_ARGS='tests/ticket11b tests/contracts --tb=short --show-capture=no'` | [194 passed、1 skipped](joint-ticket-first.log) |
| `make test PYTEST_ARGS='tests/contracts tests/ticket11b --tb=short --show-capture=no'` | [194 passed、1 skipped](joint-contracts-first.log) |

## 播种与完整门禁

- [make test](test.log) 最终 **1037 passed，1 skipped，9 warnings**，耗时 17 分 20 秒。全量和两种联合运行均跳过可选 live iCode 测试。9 条警告来自 SQLAlchemy Result.tuples() 弃用提示。

- [空库](seed.log) 和 [11a 基线升级](upgrade-11a.log) 均在独立 PostgreSQL 库、MinIO 临时桶和 bare Git 目录执行。升级组先从 5a1df2d 导出完整 backend、scripts 和 fixtures 并运行该版本的 make seed。两组都在当前代码运行两次 make seed、一次 make demo-reset，每轮读回 8 条模式证明、审计列表和详情 200、demo-gate-11b PASS 与 54 条稳定试次。升级组额外核对 demo-gate-09 原始试次 UUID。
- [make arch-check](arch-check.log) 通过 7 项导入契约、7 项架构测试、Ruff、mypy 179 个源文件和 ESLint。[make openapi](openapi.log) 与 [make web-verify](web-verify.log) 均通过。
- [整票文件清单](files.txt) 和 [手写源码行数](source-lines.log) 以 5a1df2d 为基线。最长 349 行。已跟踪与未跟踪路径均检查了 [数据库 schema、ORM、Alembic](schema-zero-diff.log)、[domains/kb](kb-zero-diff.log)、[ports/platform_a](platform-a-zero-diff.log) 和 [原 harness 契约](harness-zero-diff.log)，结果均为 0。
