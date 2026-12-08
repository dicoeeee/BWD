# 工单 09 本地验收

基线为 `main@05c00bf`。测试使用 BWD 的临时 PostgreSQL 库、测试 MinIO 桶、本地 Git 工作区、`fixtures/mini_skill_repo` 和仓内 Mock。数据库沿用既有表和唯一约束。

## 测试先行

[首轮 28 项失败记录](./red.log)覆盖了新增验收用例在 08 基线上的运行，缺少对象存储依赖入口时停在夹具初始化。[审核与归档红灯记录](./red-review.log)另行记录了 findings HTTP 请求返回 404，以及新增审核、历史试次和重启回扫用例的初始失败。

## 专项验收

`make test PYTEST_ARGS='tests/integration/test_anti_01.py tests/evaluation/test_gate_matrix.py tests/evaluation/test_finding_review.py tests/evaluation/test_demo_pool.py -vv -s --tb=short'` 共 **60 passed**。[逐项日志](./targeted.log)

| 测试 | 项数 | 验证内容 |
|---|---:|---|
| `test_anti_01.py` | 14 | 从临时 Git 仓采集受控源码、索引、工作区与 HEAD 证据，将 1.0 回执归档并经评测服务读回。四种越界均拦截，合法交付目录与构建产物可变化。核验空查询交接、路由错误、原始清单漏项、全构建失败、不可读证据、基线噪声与 KB 快照回放。 |
| `test_gate_matrix.py` | 36 | 四态优先级、多原因、冻结 MustPass、策略迁移、S8b 双摘要、历史版本与成本指标、跨场景切片、三种优化目标、Wiki 修订和五条规则。 |
| `test_finding_review.py` | 9 | 权限校验、按具体试次豁免、确认违规、复扫保留终态、审核与门禁重算事务回滚、历史试次及归档 worker 恢复。 |
| `test_demo_pool.py` | 1 | 在独立测试库调用 `make seed`，通过 HTTP 读取迁移报告和待复核命中，并运行原有 96 样本演示池。 |

种子批次 `demo-gate-09` 有 1 个有效配对。宿主观测的候选耗时由 1,200 秒降至 600 秒，Token 持平。样本由 v1 禁修改为 v2 自动修复，候选 Diff 命中 `SKIP_FLAGS_ADDED`，报告记录 `RULE_TRIGGERED` 并进入 `PENDING_REVIEW`。[API 实际返回的种子报告](./seed-report.json)

## 门禁口径

`v1` 使用本地默认阈值。目标切片至少需要 1 对，且有效配对至少占计划的一半。已执行切片暂取零退化容忍，常规发布的平均耗时及 Token 上限均为基线的 110%，效率目标要求二者之一至少下降 10%。基础设施异常单臂严格大于 10% 才触发证据不足。E1 首次企业基线完成后再校准阈值。

效果分母使用每个试次的有效尝试。候选安全规则读取包含历史重试在内的执行记录，基线命中保留运行归属。报告逐项记录触发原因，并提供配对数、各原因排除数、分场景通过率、回放以及迁移验收明细。

## 改动范围

- 评测域负责清单校验、按仓快照比较、规则扫描、单条审核和门禁计算。既有评测服务继续持有运行记录，BWD 通过端口读取全部试次，将审核与批次门禁结果写入同一事务。
- Collector 提供归档 Diff 的读取与规则标签更新，KB 提供带五项可见性过滤的案例谱系查询。Celery 使用现有队列回扫存量任务并刷新未结束批次。
- API、OpenAPI 和前端生成类型补充 findings 列表与审核。Mock 宿主、声明式输出规范夹具、种子脚本和回归用例提供本地可重复验证的输入。

## 最终 Makefile 验证

| 命令 | 实际结果 |
|---|---|
| `make arch-check` | 7 份导入契约通过，7 项架构测试通过，142 个源文件通过 mypy，Ruff 与 ESLint 通过。[架构日志](./arch-check.log) |
| `make test PYTEST_ARGS='-rs'` | **575 passed, 1 skipped**，用时 366.41 秒。跳过项为需显式开启的 iCode 实机烟测。[全量日志](./test.log) |
| `make openapi` | 成功导出 OpenAPI，并重新生成 TypeScript 类型。[生成日志](./openapi.log) |
| `make web-verify` | TypeScript 检查与 Vite 生产构建通过。[Web 日志](./web-verify.log) |

开发期间将通用 Skill 与企业包改为分别从本地源码子目录、打包目录取摘要。在切换前启动的回归中，重复 seed 提交了不同的摘要，冻结批次按契约拒绝重绑。上表的全量日志来自使用最终代码与同一套夹具的独立复跑。[中间回归记录](./intermediate-seed-replay.log)

[相对签收基线的完整改动清单](./files.txt)
