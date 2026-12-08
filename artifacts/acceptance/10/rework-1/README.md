# 工单 10 · 第 1 轮返工

基线 `main@43aa360`。本轮基于已进入 `in_review` 的工作区修改，前置 05、07 已签收。以下结果供三方复验。

## 红灯记录

先加入覆盖九项缺陷的 16 个场景。修复前为 **13 failed, 3 passed**。对照场景中，先跑早周能完成归并，经过中间周能发现复发。直接逆序或跳周时对应断言失败。[初次逐项结果](./red.log)

单独执行直接 reset 复现了多余模式。进一步覆盖了最后一张成员卡已经脱离的衍生模式，以及分析游标推进到 W52 后初始 8 个模式的四周频次被清零。兼容性测试另复现了旧格式已评分卡丢分，以及仅早周活跃的模式在倒序补跑后状态错误。各测试先得到失败结果，再修复对应路径。[直接重置](./red-reset.log) · [孤立衍生模式](./red-orphan.log) · [跨周重置](./red-seed-week.log) · [旧版无成员模式](./red-legacy-seed.log) · [旧卡与早周状态](./red-compat.log)

## 复验对照

| 项 | 实现及可复验结果 | 回归测试 |
|---|---|---|
| 1 · 低置信度卡 | 同周和次周重跑保留原有措辞、评分、备注及有效模式归属。新任务仍独立调用 Agent。覆盖未评分、评错和评对三种记录。旧版已评分的干净通过卡在原证据吻合时可补齐成本标记并保留人工结论。 | [低置信度与旧卡兼容](../../../../backend/tests/workbench/test_rework_attribution.py) |
| 2 · 不可抗力 | 对编号只解析其对应叶节点，保留同路径的其他分类。六任务样例中基础设施、权限、已确认 Flaky 分别计 1、2、1，疑似 Flaky 和上传失败产生归因卡。 | [S3 分类用例](../../../../backend/tests/workbench/test_rework_attribution.py) |
| 3 · 复用卡失效 | W44 来源收到人工 Diff 并重新获评准确后，原 `card_id` 保留。W48 两张复用卡中，未复核的一张重新调用 Agent，另一张保留人工评分。 | [模板重评用例](../../../../backend/tests/workbench/test_rework_attribution.py) |
| 4 · 相邻周乱序 | W48 补跑发现新模式后，对晚周已归因且尚无归属的卡以原结论补匹配，再刷新最新窗口。正序、倒序及两个独立事务同时发起均得到同一组四张成员，W49 滚动频次为 2。仅早周活跃的模式保持 `persistent`，W49 周榜为空。 | [三种顺序与周榜](../../../../backend/tests/workbench/test_rework_cohorts.py) |
| 5 · 合规交接与干净通过 | 策略交接和归因结论为 `valid_handoff` 的任务继续计入信号、进入抽检。30 张普通干净通过卡有 3 张进入效率模式，其中一张仅缓存读取 Token 偏高。调整成本后重新选出 3 张。上一周成本相同的 10 张均作对照。 | [聚类、对照组与 KPI](../../../../backend/tests/workbench/test_rework_cohorts.py) |
| 6 · 演示重置 | 对比种子初始化时每张卡的归属。纯演示库补跑至 W52 后，reset 恢复 8 个模式及各自初始状态、频次和分数。混有非演示数据时，连续两次 reset 均恢复演示卡归属，保留外部成员、独立模式和分析游标。普通 seed 保留上次分析的归属。 | [演示重放与隔离](../../../../backend/tests/workbench/test_rework_seed.py) |
| 7 · 中间周复发 | W49 解决、W50 达到反弹阈值、W51 回落时，分别运行 W50、W51 和直接补跑 W51 均得到 `regressed`。发布前占比为零时保持观察。 | [发布观察用例](../../../../backend/tests/workbench/test_rework_lifecycle.py) |
| 8 · 回滚归属 | R1 回滚恢复独立提案及同一模式上的 R1 提案。由 R2 重新发布的提案保持 `released`，R2 的模式绑定与观察起点保留。重复回调保留已进入下一步的提案状态。 | [提案与模式回滚用例](../../../../backend/tests/workbench/test_rework_lifecycle.py) |
| 9 · 路由关闭 | 经真实 HTTP 请求识别工作台只读连接使用的连接池。应用 lifespan 结束后，路由释放 Engine，原连接池的空闲连接数归零。 | [HTTP 生命周期用例](../../../../backend/tests/workbench/test_rework_lifecycle.py) |

## 实现口径

- 每个 UTC 周在普通单轮干净通过任务中比较耗时和总 Token。优先按两项中较高的百分位排序，其次比较另一项，同位用任务 ID 稳定排序。两项合用 `ceil(N/10)` 个名额。缺失或全相同的观测本身不能说明成本偏高。独立的清单错误、超时及确认违规仍按相应信号处理。
- 对照卡在现有两个文本字段使用新增枚举值 `clean_pass_control`，可查询、可抽检，并计入单轮通过率。高成本卡使用 `efficiency_issue` 和 `cost_redundancy`。OpenAPI 和前端类型已同步。[枚举契约](../../../../contracts/enums.md) · [工作台 API 契约](../../../../contracts/api.md#51-weekly-overview-attribution-audit-and-pattern-review-ticket-10)
- 新建模式的 ID 使用由创建任务派生且不含任务明文的 UUID和独立随机后缀，因此移走最后一张卡后仍可识别演示分析的来源。旧格式随机 ID 通过现有演示成员识别。纯演示库也能按分类、指纹及归因类型找回已无成员的旧模式。混合库会保留归属无法确认的旧记录。保留有外部成员、提案、发布、KB 锚点或存续软合并链引用的模式。测试在独立 PostgreSQL 库、MinIO 桶及临时 Git 目录执行与 `make demo-reset` 相同的种子入口。
- 周分析仍在一个持锁事务内完成。四周窗口以外的未复核旧卡收到晚到 Diff，等到其所属窗口补跑时再读取。周榜仍要求所选周有活跃成员。原有跨域 ANTI-03 软合并回放和权限隔离纳入专项验收。[窗口约束](../../../../backend/tests/workbench/test_rework_attribution.py) · [ANTI-03 回放](../../../../backend/tests/workbench/test_anti_03_replay.py)
- 比对 `43aa360`，数据库契约、ORM 表定义及 Alembic 迁移的差异为空。以返工前工作区为准，本轮修改或新增 17 个 Python 源文件，最长为 `patterns.py` 的 331 行。[逐文件改动](./files.txt)

## 验证命令

| 命令 | 结果 |
|---|---|
| `make arch-check` | 7 项导入契约、7 项架构测试通过，Ruff、mypy（152 个文件）及 ESLint 通过。[架构检查](./arch-check.log) |
| `make openapi` | 导出 OpenAPI 并生成前端类型。[生成日志](./openapi.log) |
| `make web-verify` | TypeScript 类型检查和 Vite 生产构建通过。[前端验证](./web-verify.log) |
| `make test PYTEST_ARGS='tests/workbench tests/integration/test_anti_03.py tests/collector/test_report.py tests/test_demo_seed.py::test_repeat_seed_and_reset_touch_only_managed_main -vv --tb=short'` | **77 passed**，其中本轮新增 **23** 项。覆盖真实 HTTP、并发事务、跨域 ANTI-03 和演示重置。[逐项日志](./targeted.log) |
| `make test` | **765 passed, 1 skipped**，耗时 11 分 11 秒。跳过项为按 `BWD_RUN_LIVE_ICODE_SMOKE` 开关运行的 iCode 实机烟测。[全量日志](./test.log) |
| 归因、归并、观察、回滚和路由专项 | **20 passed**。完整命令见日志首行。[领域专项](./domain.log) |

[本轮逐文件改动](./files.txt) · [首次交接记录](../README.md)
