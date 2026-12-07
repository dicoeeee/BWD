# 工单 08 第 1 轮返工

基线为 `1408b89`。本轮使用 BWD 仓内夹具、一次性 PostgreSQL 测试库和本机 MinIO。

## 返工内容与复验

| 项目 | 实测行为 |
| --- | --- |
| 冻结批次的单次运行入口 | 清单已提交且尚未派发时，逐项修改题目、版本、臂、重复序号、产品、模型、快照、包摘要、下载配置或幂等键均返回 409，写入端收到 0 个越界请求。合法初次试跑和补跑均可重放并取回原 UUID。独立执行与首次冻结竞争同一 ID 时，只有一方能认领。 |
| 缺失输入的样本清理 | 在 MinIO 删除冻结版本的输入后，两次 PATCH 均可置为 `excluded` 或 `suspect_defect`，输入读取次数为 0，版本号、内容摘要和数据集清单保持一致。混入内容变更仍须校验输入。 |
| 双臂容量和 P95 | 一个迁移样本的对照、候选分别耗时 80、10 分钟，另有一个 20 分钟样本重复 3 对，实际执行总计 210 分钟，即 3.5 容器小时。4 路并发时，最长单臂决定 P95 估算为 96 分钟。另一例由总负载决定 P95。两个用例均核对预览、建批和逐臂回执。 |
| 迁移基线复现 | 生产 `must_fix` 旧版本必须有复现环境与该版本的成功凭据。写入下一版本时在同一事务留存已验证旧版的内容摘要。重建服务后，旧版验证通过的正例可派发；缺环境、未验、失败、仅其他版本通过以及早期来源遗失的反例在预览和建批时均被拦下，没有新增清单或运行。 |
| 历史来源与分组 | 编辑恢复早期快照中已记录的生产任务来源，禁止换源。旧 `dev` / `holdout` 版本可原位停用。内容编辑默认生成 `regression` 新版本，显式用预留分组新增版本会被拒绝。 |
| 共享读取与治理权限 | Alpha 身份可读取 Beta 的样本、热图、选样预览、批次和运行结果。相同身份提交样本治理、冻结或取消操作返回 403。读取范围已写入 `contracts/api.md` §4。 |

新增用例逐项结果见 [本轮 20 项回归](targeted.log)。修复前分别留存了 [冻结约束](frozen-red.log)、[样本清理与历史继承](sample-lifecycle-red.log)、[容量估算](capacity-red.log)、[迁移基线资格](migration-repro-red.log) 和 [连接池竞争](pool-red.log) 的失败记录。

## 验收命令

| 实跑命令 | 结果 |
| --- | --- |
| `make arch-check` | 7 项分层契约与 7 项架构测试通过。Ruff、mypy（132 个文件）和 ESLint 通过。[日志](arch-check.log) |
| `make test` | 499 passed，1 skipped，耗时 406.53 秒。跳过项为可选 iCode 实机烟测。[全量日志](test.log) |
| `make openapi` | OpenAPI 与前端 TypeScript 类型生成成功。[日志](openapi.log) |
| `make web-verify` | TypeScript 类型检查和 Vite 生产构建通过。[日志](web-verify.log) |
| `make test PYTEST_ARGS='tests/evaluation/test_frozen_run_entry.py tests/contracts/test_eval_sample_lifecycle.py tests/evaluation/test_migration_capacity.py tests/evaluation/test_migration_repro.py tests/evaluation/test_eval_shared_reads.py -vv --tb=short'` | 新增 20 项通过。[日志](targeted.log) |
| `make test PYTEST_ARGS='tests/contracts/test_eval_service.py tests/contracts/test_eval_samples.py tests/contracts/test_eval_sample_lifecycle.py tests/contracts/test_eval_runs.py tests/evaluation -vv --tb=short'` | 工单 08 评测专项 75 项通过。[日志](evaluation.log) |

[本轮改动文件清单](files.txt)

## 已决策的 P2

针对未上线旧实现“先复现、后覆写原输入文件”的兼容处理继续记录为 P2。既有历史数据缺少能证明指定旧版已通过复现的记录时，该旧版不能充当生产必修迁移基线。快速演示沿用实测耗时日志，未新增 2 秒硬断言。
