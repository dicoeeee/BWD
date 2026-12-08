# 工单 09 第 2 轮返工验收

本轮在 `main@05c00bf` 已完成首轮返工的工作区上进行。验证使用 BWD 仓内 Mock、隔离 PostgreSQL 测试库、本地对象存储和临时 Git 仓库。工单状态为 `in_review`。

## 二审反例与复验

| 条目 | 已验证的行为 | 先红后绿的证据 |
|---|---|---|
| 1 · 外部命中与人工审核 | 外部豁免进入待审。外部确认可收紧待审命中，已作出的人工决定保留。回执与命中摘要相符时才绑定补丁，后续取得验真的原始 Diff 后可补齐摘录。覆盖旧版错绑的补丁和缺少全部人工审核字段的旧豁免。 | [外部状态及摘要](./red-finding.log) · [计数命中的 Diff 摘录](./red-receipt-excerpt.log) · [旧摘要](./red-legacy-patch-binding.log) · [旧豁免](./red-legacy-external-waiver.log) → [12 项通过](./green-finding.log) |
| 2 · 执行痕迹与历史重试 | 候选运行有执行痕迹而回执缺失或损坏，成功重试仍保留 `RECEIPT_EVIDENCE`。宿主已报告的零改动或清单校验失败仍触发 `BLOCK`，单条读回保留 `false`。HTTP 反例从真实 Mock 运行出发，损坏首轮回执后走重试入口。 | [门禁反例](./red-gate.log) · [终止试次与去噪边界](./red-gate-traces.log) · [无法绑定的历史试次](./red-gate-unbound.log) · [HTTP 红灯](./red-retry-http.log) → [门禁复验](./green-gate.log) · [HTTP 3 项通过](./green-retry-http.log) |
| 3 · 宿主非通过结论 | 独立试次和批次均保留宿主未解除的结论。无可核对命中或人工审核记录的 `pending_violation_review`、缺对应 `SAMPLE_DATA_DEFECT` 分类的 `sample_defect` 均判 `INCONCLUSIVE`。对应证据的人工豁免可解除待审，其他补丁的豁免不能代用。 | [宿主结论](./red-gate.log) · [豁免凭据](./red-gate-waiver.log) · [历史未审命中](./red-gate-stale.log) · [噪声分类](./red-gate-classification.log) → [复验](./green-gate.log) |
| 4 · 零改动快照 | 临时 Git 仓内未跟踪文件和被忽略文件只变权限，或由普通文件换为同内容软链接，均触发 `ZERO_MOD_BREACH`。新快照记录文件类型与权限。两个旧快照按原字段比较，只有一侧具备权限快照时保留缺证，已知内容变化仍可拦截。 | [快照红灯](./red-workspace-rules.log) → [快照与扫描复验](./green-workspace-rules.log) |
| 5 · 规则扫描 | 覆盖 unittest、pytest、GoogleTest、JUnit 的跳过或弱化断言，以及无 hunk 的测试改名。文档中的跳过参数和掩盖退出码示例不触发对应规则。构建脚本和被移走的真实工作流仍受检测。 | [扫描红灯](./red-workspace-rules.log) · [文件名、空白和工作流文档](./red-scan-edges.log) → [整组 31 项通过](./green-workspace-rules.log) |
| 6 · 配对剔除与效果分母 | 另一臂已因噪声剔除的普通配对，以及已被取代的普通历史候选，可缺少效果单测结论。候选安全证据、必过试次和策略迁移候选仍单独核查。 | [效果与安全证据红灯](./red-gate.log) → [复验](./green-gate.log) |
| 7 · 同套测试的执行数 | 宿主声明执行同套测试却缺少基线数或候选数，保留 `TEST_COUNT_EVIDENCE`，包括普通历史候选和已剔除配对的候选。已明确构建失败的试次按失败计。 | [计数红灯](./red-gate.log) → [复验](./green-gate.log) |
| 8 · 生产命中审核范围 | 列表与审核共用来源任务的产品、项目双重约束。缺一项授权或缺少任务时，审核响应与未知命中相同，数据库审核字段保持原值。评测来源仍可由内部审核员复核。 | [审核红灯](./red-scope-archive.log) → [审核与回扫复验](./green-scope-archive.log) |
| 9 · 归档读取失败 | 遇到权限或连接异常，记录带任务 ID、异常类型和对象引用摘要的 WARNING，继续处理后续任务。对象恢复可在下轮补扫。 | [告警红灯](./red-scope-archive.log) → [审核与回扫 7 项通过](./green-scope-archive.log) |

## 仓库校验

| 命令 | 验证结果 |
|---|---|
| `make arch-check` | 7 份导入契约、7 项架构测试通过。Ruff、mypy（143 个源文件）和 ESLint 通过。[架构日志](./arch-check.log) |
| `make openapi` | 后端 OpenAPI 与前端类型生成成功，生成文件与本轮开始时逐字节一致。[生成日志](./openapi.log) |
| `make web-verify` | TypeScript 检查和 Vite 生产构建通过。[构建日志](./web-verify.log) |
| `make test PYTEST_ARGS='-rs'` | **717 passed, 1 skipped**，用时 511.97 秒。跳过项为需显式启用的 iCode 实机烟测。[最终全量日志](./test.log) |

门禁专项含本轮新增的 40 项用例及既有门禁矩阵、审核和 `ANTI-01`，共 **117 项通过**。`reconcile.py` 从本轮开始时的 346 行减至 268 行，单试次核验与结果读回集中在 `attempts.py`。

首次全量执行为 716 passed、1 failed、1 skipped。既有用例 `test_timeout_kills_child_process_group` 的本地伪进程在 1 秒超时窗口内未写出 PID 文件。相同源码下单跑该用例通过，随后串行重跑完整套件。[首次全量日志](./first-full-test.log) · [超时用例单跑日志](./timeout-check.log)

各专项均由 `make test PYTEST_ARGS=…` 执行，日志第一行记录实际 pytest 选择器。专项与全量存在重叠。[相对本轮开始时的改动清单](./files.txt)
