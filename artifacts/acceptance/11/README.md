# 工单 11 三方验收材料

基线为 `main@4691a70`，当前为 `in_review`，等待三方验收。工单 11 交付工作台提案生成与审核、S8 离线预检、每周 Celery 任务，以及标准评测批次的真实回执校验。09、10、10a 已在基线签收。新增源码、测试与夹具已登记 Git 的 intent-to-add 标记，`git diff 4691a70` 可直接审阅实现。所有证据来自仓内夹具、真实本地 Git、PostgreSQL、MinIO 和 HTTP 接口。[工单](../../../tasks/11-workbench-diff-proposals-and-s8.md) · [改动文件清单](./files.txt)

## 验收命令

| 范围 | 实跑命令与结果 |
| --- | --- |
| 红灯 | 先记录缺失的夹具和校验，再记录尚未实现的 HTTP 入口。合并后的增长上限和跳过项也各有失败断言。首行是实际命令。[红灯摘要](./red.log) · [完整原始日志](./red-full.log.gz) |
| 定向回归 | `make test PYTEST_ARGS='…'` 通过 87 条。日志首行列出完整参数，后面保留所有 pytest 节点名。[定向日志](./targeted.log) |
| 既有 harness 契约 | `make test PYTEST_ARGS='-vv tests/contracts/test_skill_harness.py'` 通过原有全部 7 条，包括 `mini_fixture` 和 `real_repo` 两种绑定在本地夹具上的测试。[契约日志](./harness.log) |
| 架构与静态检查 | `make arch-check` 通过。7 项导入契约、7 条架构测试、Ruff、mypy 和前端 ESLint 全部通过。[架构日志](./arch-check.log) |
| API 契约与前端 | `make openapi` 和 `make web-verify` 通过。对照基线，46 个已有 HTTP 操作一致，130 个已有 schema 名称全部保留，新增 7 个工作台操作。标准批次按本票要求执行真实回执准入。[OpenAPI 差异与日志](./openapi.log) · [TypeScript 与 Vite 构建](./web-verify.log) |
| 全量后端 | `make test` 通过 800 条，跳过 1 条需显式启用的 live iCode smoke。 [全量日志](./test.log) |
| 基线用例与表结构 | 原有 786 个 pytest 节点全部保留，新增 15 个。规范 SQL、ORM 和 Alembic 的 15 个跟踪文件逐字节一致，对应目录新增文件数为 0。[用例清单对照](./collection.log) · [零改表证明](./schema-zero-diff.log) · [手写文件行数与生成物清单](./source-lines.log) |

## 关键场景与回读

| 场景 | 验证结果 |
| --- | --- |
| 每周生成与权限 | `WORKBENCH_LOCK` 下先保留模式槽位，再调用 Agent。实测跨周并发只有一次生成调用，6 个在途状态均去重。同周驳回后的自动重跑跳过该模式，人工重提得到新的提案 ID。证据卡固定在创建时，按源任务的产品和项目双重过滤。每周报告与三种预检状态共用同一周键，Celery 注册任务可直接重放。[S7 流水线测试](../../../backend/tests/workbench/test_s7_pipeline.py) |
| 人工建单与改稿 | 具备相应授权的审核人可创建独立提案。改稿后 S8a 产生新回执，过期的 Diff 哈希或回执得到 409。被阻断的提案须先改稿重检。普通用户建单或审核得到 403，超出审核人产品或项目授权的私有源文件也无法建单。[HTTP 审核与权限测试](../../../backend/tests/workbench/test_s8_review.py) |
| 漂移与真实报错 | 改动受管的 `SKILL.md` 后，真实 catalog 报告规格来源变更。返回 `ENTRY-001` 和关联用例 `MINI-002`，审核记录含确认人、原摘要和更新后摘要。重复用例 ID 同样退出 2，进入 `s8a_blocked`。[待复核与确认的请求响应](./spec-review.json) · [重复 ID 的请求响应](./duplicate-case.json) |
| 缓存与最终包 | 企业配置或 KB 改动可以复用经验证的通用回执。通用源码、评测提交、封存证据、运行配置或允许跳过项发生变化时重跑。合并阶段全量执行 catalog、check、isolation、regression，复验 Profile、输出规范、通用分支及 UTF-8 字节净增长。实测两份单独合规的改动合并后超限返回 409。三仓合并测试从 Tag 复算摘要，覆盖 KB 快照、执行临时文件和 `.DS_Store`。[合并边界测试](../../../backend/tests/workbench/test_s8_merged_checks.py) · [实测 S8b 回执与持久化阶段结果](./s8b-receipt.json) · [工作库 Tag 摘要复算](./tag-digests.json) |
| 真实评测门禁 | L4 按回执校验并固化候选 Tag、快照及两份摘要。S8a 冒充 S8b 的实际 HTTP 响应为 409，独立 SQL 查询确认清单和试次均保持 0。定向测试还覆盖缺失 ID、失败的合并回执、Tag 或任一摘要不匹配，以及域内历史清单的 `BLOCK / S8B_EVIDENCE`。[409 与试次计数](./batch-409-zero-trials.json) · [L4 门禁测试](../../../backend/tests/workbench/test_s8_gate.py) |
| Profile 迁移 | 调整处置列、放宽禁修规则及改动输出规范产生高风险提案。迁移示例为 Java 非 MustPass 样本，普通标签选取 Rust。审核人确认既有版本 1 与 2 后，通过的 S8b 回执把它带入批次，实测旧、新预期各执行 1 次。工作台通过评测端口读取版本。[建单、确认、合并和派发的请求响应](./policy-migrations.json) |

## 演示种子与复现

普通 `make seed` 在工作演示库运行两次，得到同一候选 Tag 和同一评测批次。工作库已有早期冻结的 `demo-gate-09`，此次用新批次承载真实回执，保留既有试次与签审记录。真实候选已通过 S8b，演示评测批次的 `PENDING_REVIEW` 来自其保留的 `RULE_TRIGGERED` finding。[工作库种子日志](./seed.log) · [工作库实际回执与批次](./live-seed.json)

在独立数据库、MinIO 桶和 Git 目录执行 `make seed`、重复 `make seed`、通过 HTTP 驳回演示提案，再执行 `make demo-reset`。两次普通 seed 的四张提案和回执一致，重置恢复了提案状态、Diff、风险及迁移计划，也保留了已验证的 Tag。该隔离库有 363 个任务，W48 报告计入 96 个任务。定向测试复用 10a 的 Git 模板和精简种子夹具。[实跑日志](./seed-reset.log) · [周报、提案和重置前后响应](./seed-report.json)

从仓库根目录运行 `backend/.venv/bin/python artifacts/acceptance/11/capture.py` 可在独立资源中重建 HTTP 证据。追加 `--live` 可回读工作库的演示候选和批次。请求通过绑定到回环地址的 Uvicorn 服务发送。快照保留原始请求体、响应体、HTTP 状态码及服务端请求 ID。[采集脚本](./capture.py)
