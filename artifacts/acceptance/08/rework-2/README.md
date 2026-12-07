# 工单 08 第 2 轮返工

基线 `1408b89`。回归使用 BWD 仓内的正常与失败输入、一次性 PostgreSQL 数据库，以及本机 MinIO 或测试对象存储。复现检查按 Mock 运行器的现行规则核验指定版本的输入、构建命令和错误指纹。

| 二审问题 | 复验结果 |
| --- | --- |
| P1 · 旧时间戳被用作迁移基线凭据 | 旧版生产必修样本同时需要该版的通过记录及符合现行规则的输入。旧时间戳遇到命令不匹配、指纹不匹配或对象缺失时，预览和建批均返回 409，查询该批次返回 404。有效旧版可正常作为对照，两个臂分别回报 v1、v2。 |
| P1 · 新数据集冻结漏检历史生产来源 | 冻结在同一事务内锁定所选样本的当前版本，恢复最早记录的来源，再核验生产必修样本。全选和显式混选出现无凭据或无效凭据时整批拒绝。单独选择合规样本可以冻结，问题样本修正、验证后也能冻结。既有相同清单可幂等重放。 |
| P1 · 同批次重放混淆 JSON 类型 | 同一批次号按与单次运行一致的契约载荷检查两臂配置。嵌套对象或数组中的 `true` 与 `1`、`false` 与 `0`、字符串与数字、`null` 与字符串均能区分。仅调整对象键序时返回原清单，类型冲突返回 409，试次数与 UUID 保持一致。含 `1e20` 或 `-0.0` 的相同配置经 PostgreSQL JSONB 往返后，批次和冻结单试次也能取回原运行。 |
| P2 · PATCH 与样本列表来源不一致 | 仅将旧版标为 `excluded` 或 `suspect_defect` 后，PATCH、带状态过滤的 GET 列表和冻结集查询均返回同一历史来源；无来源的对照样本仍返回 `null`。数据库内的旧快照与内容摘要保持原值。 |

[迁移准入红测](migration-repro-red.log) · [冻结红测](freeze-red.log) · [JSON 类型红测](batch-json-red.log) · [JSONB 数值往返红测](batch-json-numbers-red.log) · [来源回读红测](provenance-red.log)

## 实跑命令

| 命令 | 结果 |
| --- | --- |
| `make arch-check` | 7 项分层契约与 7 项架构测试通过。Ruff、mypy（132 个文件）和 ESLint 通过。[日志](arch-check.log) |
| `make test` | **513 passed, 1 skipped**，耗时 423.47 秒。跳过项为可选 iCode 实机烟测。[全量日志](test.log) |
| `make openapi` | 生成 OpenAPI 和前端 TypeScript 类型。[日志](openapi.log) |
| `make web-verify` | TypeScript 类型检查和 Vite 生产构建通过。[日志](web-verify.log) |
| `make test PYTEST_ARGS='tests/evaluation/test_legacy_repro_admission.py tests/evaluation/test_freeze_admission.py tests/evaluation/test_batch_replay_json.py tests/evaluation/test_sample_provenance.py -vv --tb=short'` | 本轮 14 项回归通过。[逐项日志](targeted.log) |
| `make test PYTEST_ARGS='tests/contracts/test_eval_service.py tests/contracts/test_eval_samples.py tests/contracts/test_eval_sample_lifecycle.py tests/contracts/test_eval_runs.py tests/evaluation -vv --tb=short'` | 工单 08 评测专项 89 项通过。[逐项日志](evaluation.log) |

[本轮改动清单](files.txt)

一期评测读取继续对内部产品透明共享。上轮“先复现后覆写原文件”的兼容事项沿用原 P2 决策。
