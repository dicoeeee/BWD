# 工单 08 验收记录

基线为 `1408b89`，状态为 `in_review`。[变更文件清单](files.txt)。验证环境使用 BWD 自带的失败输入、`mini_skill_repo`、本机 PostgreSQL 和 MinIO。

第 3 轮返工修复全量冻结的并发快照问题，成员选择和复现准入读取同一份数据。专项 19 项通过，全量 516 项通过、1 项跳过。[第 3 轮验收包](rework-3/README.md)

第 2 轮返工修复 3 项 P1 和 1 项 P2，全量 513 passed、1 skipped，工单保持 `in_review`。[第 2 轮验收包](rework-2/README.md)

第 1 轮返工的 20 项回归与全量 499 passed、1 skipped 已完成，工单保持 `in_review`。[本轮验收包](rework-1/README.md)

## 可复核的行为

| 验收项 | 实测结果 |
| --- | --- |
| 两库所有权 | 将 BWD 清单表与既有服务的四张表放进两个独立 PostgreSQL 数据库，完成冻结、提交和查询。派发时从新连接已能读到提交后的清单。 |
| 预览与冻结 | Java 单样本重复 3 次，得到 3 对、6 次执行、2.5 容器小时。标准发布同时纳入 Python MustPass 和配置的跨场景切片，重叠规则取最大重复次数。 |
| 版本与复现 | 修改生产样本后保留来源，必须针对新版本复现。Mock 校验仓内失败夹具的镜像、命令、错误指纹及输入内容，伪造失败文本、替换源码或镜像会被拒绝。 |
| 基线存量版本 | 旧托管 URI 首次执行在版本行锁内固化。独立 Mock 重启后使用持久化的输入摘要证明。旧批次已有试次且缺少输入证明时，继续派发返回冲突，原键仍可取回原 UUID，新批次及独立 legacy 调用可建立绑定。 |
| 崩溃恢复与迁移 | 两次派发后模拟丢失回执，重建编排实例并重试，最终 4 次执行各有唯一 UUID。确认的策略迁移用旧版跑对照、新版跑候选，仅计 1 对。 |
| 补跑与取消 | 相同键及相同载荷复用 UUID，改载荷返回 409。竞争补跑只有一个新尝试生效。取消后恢复序号最高的未取消尝试，两臂所有尝试及候选违规证据可回查。 |
| Demo 种子 | `ds-v1.0` 含 96 个不同输入，四种语言各 24 个、三个难度各 32 个，24 个语言 × 分类 × 难度组合各 4 个。30 个 MustPass，15 个交接或禁修样本。2 个草稿和 2 个疑似缺陷留在管理池。 |

[旧输入兼容](legacy-input.log) · [种子写入](seed.log) · [工作演示库回读](seed-readback.log) · [既有 seed/reset 回归](seed-regression.log) · [逐项测试与整批耗时](targeted.log)

## 使用约定

- 标准发布的跨场景样本由 `BWD_EVAL_CROSS_SCENARIO_TAG` 选取，默认值为 `cross_scenario`。比较预览与提交时使用相同的 `dataset_version`、`is_standard_release`、选样规则与迁移映射。
- 客户端复用同一个 `batch_run_id` 和提交载荷即可恢复派发。Mock 的 P95 依据为 `heuristic_from_avg`，快速演示回传的容器耗时、Token 和回放证据均来自本地模拟。
- 数据库沿用基线 DDL。本票的 `rule_triggered` 为模拟服务回执，门禁裁决属于工单 09。

## 实跑命令

| 命令 | 结果 |
| --- | --- |
| `make test` | **479 passed, 1 skipped**，耗时 381.27 秒。跳过项为可选 iCode 实机烟测。[全量日志](test.log) |
| `make arch-check` | 7 项 import-linter 契约、7 项架构测试通过。Ruff、mypy（131 个文件）和 ESLint 通过。[日志](arch-check.log) |
| `make test PYTEST_ARGS='tests/contracts/test_eval_service.py tests/contracts/test_eval_samples.py tests/contracts/test_eval_runs.py tests/evaluation -vv -rP --tb=short'` | 55 passed。快速模式从提交到读取全部结果，标准切片 68 次执行耗时 0.325 秒，完整数据集 192 次执行耗时 1.038 秒。[日志](targeted.log) |
| `make openapi` | 生成 OpenAPI 和前端类型。相对基线新增 12 个路径、40 个 schema；原 22 个路径与 72 个 schema 逐项相同。[生成日志](openapi.log) · [比对记录](openapi-check.log) |
| `make web-verify` | TypeScript 类型检查与 Vite 生产构建通过。[日志](web-verify.log) |
| `make seed` | 工作演示库已生成 `ds-v1.0`。重复播种和重置的三项集成回归通过。[日志](seed.log) · [回归记录](seed-regression.log) |

## 实现前的失败用例

[HTTP 接口](red-http.log) · [Demo 样本池](red-demo.log) · [来源与不可变输入](samples-red.log) · [可信复现夹具](repro-fixtures-red.log) · [旧输入固化](legacy-input-red.log) · [标签 IN](tags-red.log) · [regression 写入](split-red.log) · [清单派发](manifest-red.log) · [S8b 回执完整性](manifest-evidence-red.log) · [真实策略变化](manifest-policy-red.log) · [运行历史与取消](runs-red.log)
