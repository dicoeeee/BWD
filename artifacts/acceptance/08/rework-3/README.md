# 工单 08 三审返工

基线 `1408b89`。验证使用 BWD 仓内样本、对象存储夹具和独立的本机 PostgreSQL 测试库。

全量冻结在一条普通 PostgreSQL 查询中读取活跃样本、当前版本、历史生产来源和复现记录。冻结清单和生产必修准入都使用这批查询结果。查询按样本 ID 排序，并通过左连接保留指向缺失版本的样本头，使这种数据错误能够阻止整批冻结。同名数据集的创建和重提仍由事务锁串行处理。

## 并发回归

| 场景 | 验证结果 |
| --- | --- |
| 活跃集依次为 `{A,C}`、`{A,B,C}`、`{B,C}` | 修复前实得 `{C}`。修复后，交错期间生成的清单属于三个已提交状态之一，按版本回读一致。两个写入都完成后，用新数据集版本再次冻结得到 `{B,C}`。 |
| 冻结期间修正生产必修样本 C | C 的 v1 指纹不匹配，旧数据仍将它标为活跃。并发编辑生成 v2 并通过复现。用例验证 v1 不能借用 v2 的凭据，后续冻结可以收录 v2。 |
| 活跃样本的当前版本行缺失 | 同时存在另一个合法活跃样本时，全量冻结仍整批拒绝，按数据集版本回读也找不到该发布。 |

并发用例在独立会话中持有 A 的行锁，等冻结查询返回结果或 PostgreSQL 确认它正在等待该锁后，再提交样本变化。[修复前实跑](targeted-red.log) · [修复后逐项结果](targeted.log)

在单独的对照实验中，只去掉行锁、仍分两次查询成员与准入数据时，成员交错用例通过，但第二个用例捕获了用 v2 凭据放行 v1 的错误。这验证了两个用例分别能识别成员遗漏和跨版本借用凭据。[分次读取对照日志](split-read-red.log)

## 实跑命令

| 命令 | 结果 |
| --- | --- |
| `make arch-check` | 7 项分层契约、7 项架构测试、Ruff、mypy（132 个文件）和 ESLint 通过。[日志](arch-check.log) |
| `make test` | **516 passed, 1 skipped**，耗时 426.08 秒。跳过项为可选 iCode 实机烟测。[全量日志](test.log) |
| `make test PYTEST_ARGS='tests/evaluation/test_freeze_concurrency.py tests/evaluation/test_freeze_admission.py tests/evaluation/test_legacy_repro_admission.py tests/evaluation/test_batch_replay_json.py tests/evaluation/test_sample_provenance.py tests/contracts/test_eval_service.py::test_version_freeze_heatmap_soft_delete_and_repro tests/contracts/test_eval_service.py::test_api3_dedup_and_weighted_capacity -vv --tb=short'` | **19 passed**。覆盖并发冻结、准入、批次 JSON 重放、来源回读及数据集版本不可变。[逐项日志](targeted.log) |

工单状态为 `in_review`，等待三方验收。[本轮改动清单](files.txt)
