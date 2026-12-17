# 工单 16 · 评测与发布中心

在 `main@6400fab` 上完成菜单 ④ 的本地 Mock 自验，工作区未提交。工单 16 处于 `in_review`，等待架构师、独立复核人与用户三方签收。E1、E2、E3 均保持 `pending`。本次没有企业服务联调、生产切流或存量服务迁移。

## 功能与验收入口

| 入口 | 复核重点 |
| --- | --- |
| [对比评测与门禁](http://localhost:5173/evaluation?skill_id=ci-self-healing-local&batch_run_id=demo-gate-11b) | 同一 Skill 的在线基线和通过 S8b 的候选。选 `ds-v2.0`、执行效率、`p1_core`、`java`、`demo_tiered`，重复 2 次。去重 29 题，31 对、62 次执行，21.40 容器小时，并发 4，启发式 P95 为 386 分钟。 |
| [评测集管理](http://localhost:5173/evaluation?tab=datasets) | 全量热力图与列表筛选。切换到 alpha 检查产品、项目及 P0 写权限。批量逐项 PATCH，仅保留失败项重试。冻结以服务端同一时刻的全部 active 样本为准。 |
| [发布与回滚记录](http://localhost:5173/evaluation?tab=releases&release_id=rel-002) | 全局 KB 和各 Skill 的在线版本、双端回执、审计事件。历史 `rel-002` 有 14 天净暴露和 110 个有效家族。切换全局 KB 后回滚 Skill 需要确认兼容性。 |

[改动清单](files.txt)覆盖业务代码、契约、测试和跟踪文件。只增加了一个 HTTP 路由 `GET /api/v1/eval/datasets`。评测服务按创建时间倒序读取冻结清单并校验摘要。原有选样、门禁、发布状态机和写入授权仍由服务端裁决。

- API 3 与批次提交共用规则及 `rules[].repeats`、主目标和 S8b 确认的策略迁移。预览增加按 Skill 计算的适用样本数和两档 P0 义务。原 Python 调用保留既有的工作量返回类型。
- `GateReport.tag_slices` 只使用经宿主核验后的有效配对。迁移样本按冻结评测集成员即候选版本分组，同一组比较两臂。缺少耗时证据时该臂均值为空。旧报告缺少切片时读列表得到空数组，读详情重新计算。
- Skill 详情返回调用者自己的产品与项目授权，用于页面可编辑性判断。发布观察沿用既有可见性、同 Skill 截断与 ±30 分钟排除口径，按生效起每 24 小时投影任务数与外验成功数。全局 KB 切换事件保留时间和快照标注。
- 人工确认同时展示操作前和目标状态，逐一列出 Skill 版本、企业包摘要和全局 KB。平台 A 查询失败时，审核人须填写独立核实的版本、摘要及无在途确认。浏览器验证正向和回滚两行的四个目标、真实人工补偿、同决策重放与相反决策冲突。

## 验证证据

| 命令或环节 | 结果 |
| --- | --- |
| [先行失败测试](red.log) · [浏览器占位页](web-red.log) | 旧基线缺少数据集列表、命名报告和标签统计，浏览器找不到批次选择器。 |
| [后端专项](targeted.log) · [预览兼容回归](preview-regression.log) | 93 项专项涵盖 API、分层、观察与 ANTI-01、ANTI-04。首轮串行运行中，`test_full_mustpass_cross_scenario_and_preview_capacity` 因 Python 预览返回类型差异失败，修正后清单及中心专项 13 项通过。两组有交集，不相加。完整回归覆盖修正后的代码。 |
| [make arch-check](arch-check.log) | 7 项依赖契约、7 项边界测试、Ruff、mypy 220 个文件、ESLint 通过。 |
| [make openapi](openapi.log) · [零结构差异](schema-zero-diff.log) | 生成的 OpenAPI 和 TypeScript 连续两次校验一致。DDL、ORM、迁移及 `PlatformAPort` 相对基线零差异。 |
| [make test](test.log) | 1370 通过，1 项[预期跳过](skip.log)，耗时 1511.63 秒。未设置 `BWD_RUN_LIVE_ICODE_SMOKE=1`，未调用真实 iCode。 |
| [make web-verify](web-verify.log) | 类型检查、生产构建及 Playwright 68 项通过，含本票 12 项和既有 56 项。55 个正向页面原始错误为 0，11 个负向页面各匹配 1 条预期资源错误（9 次 409、2 次 404），另有 2 项监听规则测试。应用及意外控制台错误、页面异常、5xx、横向溢出均为 0，148 次控件边界检查无异常。 |
| [make demo 与 make demo-reset](demo-smoke.log) | 同一快速批次 31 对、62 次执行，2.141 秒完成并通过门禁。顶栏故障、锁定、人工补偿、幂等重放、重置及临时资源清理均通过。 |

工单 16 明确要求串行 `make test`，按 AGENTS.md §5.1 使用该命令做全量验收。为便于复现，[专项日志](targeted.log) 与 [兼容性回归](preview-regression.log) 首行均保留具体 `PYTEST_ARGS`。构建器对若干既有大型分块给出了体积提示。

### 浏览器与演示复现

`make web-verify` 为菜单 ④ 和已有页面分别创建数据库、MinIO 桶、Git 仓与平台状态文件。两组都经真实 API，避免其他页面切换全局快照后污染发布前提。模拟超时只推进浏览器计时器，核对原请求、批次 ID 与全部运行 UUID。未截获或改写业务响应。过期 PASS、相反人工决策、批量操作中单个输入丢失分别严格匹配一个真实 409、409、404 和对应的 Chromium 资源日志，均有页面恢复断言。正式截图均来自零原始错误的正向页面。工单 16 的 12 项中，9 项为正向页面，另 3 项为上述负向页面。

[三次计时](demo-timings.log) 均从点击提交到收到完成响应，校验完成时间、门禁和实际执行数。macOS 默认 Git 入口下，与后端全量并行时用时 3.238 秒，单独演示时用时 3.170 秒，均超过 3 秒。本机直接使用 Xcode 中同版本的 Apple Git 2.50.1 后，单独演示用时 2.141 秒。候选标签校验、选样、重复次数和计时阈值保持一致。结果依赖本机执行环境，未修改系统设置。

从仓库根目录执行以下命令可复现通过的演示。第一行只在本次 macOS 演示进程和最终串行测试中设置。[演示脚本](demo-smoke.py) 启动本地演示服务并使用独立数据库和临时桶，需空闲的 Redis 逻辑库 15。

```bash
export PATH="$(dirname "$(xcrun --find git)"):$PATH"
cd backend
PYTHONPATH=tests UV_CACHE_DIR="$PWD/../.local_runtime/uv-cache" uv run --locked python -u ../artifacts/acceptance/16-web-eval-release/demo-smoke.py
```

演示先从菜单提交新批次计时，再用种子管理的 `demo-gate-11b` 执行发布与重置演练。超时查询失败的本地故障保留原在线版本，人工核实后选择撤销发布。重置核对五条初始发布、所有在线版本与摘要、全局快照、锁和发布资格。普通用户新建的批次在临时库销毁时清理。新批次直接发布至 `completed` 的验证见浏览器端到端流程。

重置断言通过后，脚本向本次 `make demo` 的前台管理进程发送 SIGINT 正常收尾。日志末尾的 `Error 130` 对应该主动停止操作。API 和 Celery 完成关闭，清理校验通过，脚本退出码为 0。

### 1440 × 900 截图

[浅色报告](01-main-light.png) · [深色报告](02-main-dark.png) · [选样及容量](03-interactive-tag-picker-capacity.png) · [人工确认与历史观察](04-interactive-pending-manual-confirm.png) · [真实空筛选](05-empty-state.png) · [嵌入模式](06-embed-mode.png)
