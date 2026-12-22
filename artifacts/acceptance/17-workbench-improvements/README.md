# 工单 17 · 改进清单与证据

工作台以问题为入口。业务用例使用隔离数据库中的 2026-W30 数据。「本地验证通过，合并流水线仍然编译失败」在 50 个有效任务中命中 6 个。两条记录的第二轮报告显示本地和目标镜像 JDK 不一致。任务 `WB17-02` 的两侧都使用 JDK 17，外验缺少构件。审核人选择该轮并存为反例后，页面应显示 2 条支持、1 条反驳、3 条待查。

## 可以核对的行为

- 首页提供按进展、标题和证据周查找事项的入口，保留无模式的人工提案。周报进入问题后，可返回原统计周和筛选。
- 任务审计可以直接打开被引用的轮次。判断保存当时的归因、归档报告、制品地址、操作者及版本。在来源变化或问题合并后，可回看旧判断，新问题的统计重新等待核实。
- 全部 Skill 可以查看问题和人工提案，切换到所属 Skill 会保留已展开的任务和轮次。已归档 Skill 保留历史阅读。软合并族含有不可见任务时，清单和详情均执行范围校验。
- 并发核实返回真实 HTTP 409。刷新后保留用户输入，再次保存会引用新的版本。原周抽检、配置、提案审核、候选验证和评测记录仍有直接入口。

## 验证记录

| 检查 | 记录 |
| --- | --- |
| 定向回归 | `make test PYTEST_ARGS='-x --tb=short tests/kernel/test_enums.py tests/db/test_constraints.py tests/db/test_schema.py tests/workbench/test_improvements.py tests/ticket11a/test_migration.py::test_populated_0001_upgrade tests/test_rework2_patterns.py::test_adopt_preclaim_patterns'`，99 项通过，涵盖带数据的旧库升级与历史演示数据导入。 |
| 数据库迁移 | `make db-migrate`，专用迁移库两次升级后均为 26 张业务表和 4 张评测表，中间降级后为 0 和 0。 |
| 代码与接口 | `make arch-check`，7 项导入契约、7 项架构测试通过，Ruff、223 个文件的 mypy 和前端 ESLint 通过。`make openapi` 重新导出接口契约及 TypeScript 类型。 |
| 完整后端 | `env -u PYTEST_ARGS -u PYTEST_ADDOPTS -u PYTEST_PLUGINS -u PYTHONWARNINGS make test-parallel`，1391 项通过、1 项跳过、0 警告。1392 项均恰好执行一次，6 个工作进程全部核对清理。跳过项为需显式启用 `BWD_RUN_LIVE_ICODE_SMOKE=1` 的真实 iCode 冒烟。 |
| 前端与浏览器 | `make web-verify`，类型检查、生产构建、四组共 83 项通过。81 次受监测页面运行中，正向及正式截图原始控制台错误为 0。负例实收 18 个 409 和 2 个 404，逐个匹配各自的原生资源日志。应用错误、意外控制台错误、未捕获异常、HTTP 5xx、横向溢出均为 0。 |

本地运行记录位于本 worktree 的 `.local_runtime/ticket-17/`。最初的 `make test-affected` 因迁移、共享模型、接口契约和测试映射变更而选择全量，暴露了枚举描述格式与约束反例目录缺项。随后用真实旧库和旧版种子程序复核，将新表数据限定于当前版本，并把隔离 MinIO 地址显式传入历史程序。

实现提交为 `af30db9`。后端逐例报告存于 `.local_runtime/parallel/run-tl2qnug4/`，浏览器原始记录为 `.local_runtime/ticket-17/web-signed.log`。核对后的统计保存在[验收数据](verification.json)。六张 1440 × 900 正式截图已逐张检查。

## 浏览器画面

| 文件 | 操作 |
| --- | --- |
| [浅色清单](01-main-light.png) · [深色清单](02-main-dark.png) | 查看事项进展和下一步。 |
| [归档轮次](03-interactive-evidence.png) | 展开第三条命中，选择第二轮并查看外验原文。 |
| [人工判断](04-interactive-review.png) | 保存反例，核对新的计数及当时引用的版本。 |
| [真实空态](05-empty-state.png) | 查看没有改进事项的已归档 Skill。 |
| [嵌入视图](06-embed-mode.png) | 直接打开工作台内容。 |
