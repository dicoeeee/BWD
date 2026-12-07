# 工单 07 验收包

基线为 `de89184`。本轮覆盖知识库检索、Agent HTTP 工具、人工搜索和 Wiki 迁移。业务数据来自 BWD 仓内夹具。HTTP 烟测在临时 PostgreSQL 数据库、MinIO 桶和本地 bare Git 仓执行 `make seed`，再通过回环 TCP 访问 Uvicorn。迁移烟测调用已注册的 Celery 导入任务；周期扫描与导入任务在生产入口使用同一领域服务。

## 2026-12-07 评审返工

| 评审项 | 复核结果 |
|---|---|
| P1 · Wiki 提交归属 | 在真实 bare Git 仓中模拟目标写入成功、回执中断、随后另一文件推进分支。重复恢复均回填最初写入目标路径的 SHA。相同内容由其他人写入时保留冲突，已批准草稿原样重导入时沿用经 Git 历史核实的上次写入提交。 |
| P1 · 408 记账 | 对首次 Wiki 读取和已有预算的 BWD 读取分别模拟在执行中达到 60 秒。实查 PostgreSQL，首次超时零记录，成功重试从新的时间起算；已有预算仅保留先前的成功记录和起点。 |
| P2 · Wiki reject 请求 | 拒绝请求显式传入 `decision` 和 `expected_blob_sha`。后者可为 null 或 40/64 位小写十六进制 SHA。7 组输入在生成的 OpenAPI 和服务端请求模型中结果一致，HTTP 用例覆盖缺字段、格式错误与显式 null。 |

- 修复前 5 个 P1 场景全部复现。修复后执行 `make test PYTEST_ARGS='-vv tests/kb/test_wiki_migrations.py tests/kb/test_tool_budget.py tests/contracts/test_kb_git.py'`，**17 passed**。[失败断言](rework/red.log) · [逐项回归](rework/targeted.log) · [reject 契约核对](rework/reject-contract.log)
- `make test` **439 passed, 1 skipped**，338.10 秒。跳过项为可选 iCode 实机烟测。[本轮全量日志](rework/test.log)
- `make arch-check` 通过 7 项导入契约、7 项架构测试、Ruff、mypy（125 个文件）与 ESLint。`make openapi`、`make web-verify` 均通过。[架构](rework/arch-check.log) · [OpenAPI](rework/openapi.log) · [Web](rework/web-verify.log)

## 首轮改动与验证

| 交付 | 实跑结果 |
|---|---|
| 五项读取过滤与 ANTI-03 | 并发提交两个产品修订，按历史快照回放原始 PAT 锚点。在同一快照比较有、无工程授权的身份，验证私有声明对 graph、search 和 read 的影响。删除冲突声明后两个端点仍可读。复用本地 ID 的共享与产品条目返回不同正文及版本。 |
| 六个 Agent 工具与人工搜索 | BWD 检索使用快照成员、可读仓、可信范围、AI 可读性和状态过滤。主快照和历史 grep 走同一查询。长中文命中仍可翻页，正文较长的摘录计入读取配额。人工搜索接受 reviewer 的状态与 AI 可读性筛选。 |
| 共享预算与 Wiki 回退 | PostgreSQL 事务锁串行处理同一个 `(run_id, failure_object_key)`。包含第二页 grep 的检索和 Wiki 回退共享 3 次搜索、3 次读取与 60 秒期限。无活动快照时 Wiki 仍核对产品并记录空快照。 |
| 本地索引与重排 | 保留工单 06 的 512 维 stub 编码。两个 BGE 模型分别校验包含分词器和 ONNX 图摘要的 manifest。仓内微型 ONNX 图经真实 CPU Runtime 推理，并经过 PostgreSQL 重新索引和 HTTP 所用检索服务。变更编码器 pin 会生成新的索引版本。 |
| 多批次迁移 | 按产品冻结原文与摘要，调用 AgentRuntime 草拟文档。按批次抽样，在通过率达到门槛后向候选分支写入审核通过的草稿。跨批保留历史，验证缺失修订、拒绝批次、导入重试、人工编辑与 Git 写入竞态。 |
| API 与前端类型 | 生成 OpenAPI 和 TypeScript 类型，核对 11 个新增操作。真实 HTTP 烟测记录 19 次请求，包含 `403`、`404`、`408`、`409`、`429` 的完整错误体。 |

## 命令与证据

- 架构门禁运行 `make arch-check`。7 项导入契约、7 项架构测试、124 个文件的 mypy 检查、Ruff 与 ESLint 均通过。[架构日志](arch-check.log)
- 全量后端使用 `make test`，逐项专项使用 `make test PYTEST_ARGS='-vv tests/integration/test_anti_03.py tests/kb/test_tool_budget.py tests/kb/test_lifecycle_search.py tests/kb/test_wiki_migrations.py tests/kb/test_offline_models.py'`。全量 **433 passed, 1 skipped**，351.72 秒；跳过项为可选 iCode 实机烟测。专项 13 项通过。[全量日志](test.log) · [专项明细](targeted.log)
- HTTP 运行 `make test PYTEST_ARGS='tests/kb/test_seeded_tool_smoke.py -s --tb=short'`，1 项通过。同次运行在该种子环境调用 `make kb-benchmark`。[HTTP 请求与响应](http-smoke.log) · [逐题基准](benchmark.log)
- `make openapi` 与 `make web-verify` 通过。此次复用既有表，无 DDL 或迁移改动。[生成日志](openapi.log) · [11 个操作核对](openapi-check.log) · [TypeScript 与 Vite 构建](web-verify.log)
- 实现前的接口用例、长中文摘录与隐藏引用、审核后写 Git 的竞态均保留了失败记录。[接口红测](red.log) · [grep 与可见性红测](red-grep.log) · [Git 竞态红测](red-wiki-cas.log) · [改动清单](files.txt)

## 仓内检索基准

24 条中英文报错，每题指定一个期望案例，检索前固定快照与可信产品、工程。Recall@3 衡量前三个案例是否包含目标。“其他候选”按返回案例数计算。扩图后的列也计入关联案例，可用于检查图谱带来的额外误关联。

| 模式 | Recall@3 | 首条错误 | 前三名其他候选 | 含扩图的其他候选 | P95 |
|---|---:|---:|---:|---:|---:|
| 四路召回 | 24/24 | 5/24 | 48/72 | 48/72 | 14.9 ms |
| stub 重排与一跳图 | 24/24 | 1/24 | 48/72 | 48/72 | 12.7 ms |
| stub 重排与两跳图 | 24/24 | 1/24 | 48/72 | 50/74 | 12.5 ms |

每种模式对同一题集按顺序执行一轮，耗时包含数据库查询，受缓存状态影响。基准使用确定性 stub。ONNX 夹具验证加载、校验、向量维数和推理链路；企业 BGE 权重的召回质量与延迟留待 E1 验证。
