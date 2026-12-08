# 工单 09 第 1 轮返工

本轮从 `main@05c00bf` 上已有的工单 09 工作区开始。所有反例使用 BWD 仓内夹具和 Mock，涉及持久化的用例使用隔离测试库。数据库表结构和 1.0 回执字段沿用本票初版。

## 缺陷与回归证据

| 用户条目 | 实际复核的行为 | 红灯与绿灯 |
|---|---|---|
| 1、2 | 编译已经失败时，单测结果缺失不会额外产生 `VERDICT_EVIDENCE`。构建成功但缺少单测仍判缺证。两臂按配对剔除非必过噪声，候选已有违规继续参与门禁，必过与迁移候选仍需证据。 | [门禁红灯](./red-gate.log) · [门禁绿灯](./green-gate.log) |
| 3、6 | 临时 Git 仓的忽略规则覆盖受控源码时，新增文件和改写已有文件均可检出。在同一批次中，一仓违规、另一仓缺失、畸形或重复时，报告同时记录 `ZERO_MOD_BREACH` 与 `ZERO_MOD_EVIDENCE`。扫描覆盖 Python、Java 异常断言及 C++ GoogleTest 测试、断言宏和恒真断言。 | [证据与扫描红灯](./red-evidence.log) · [证据与扫描绿灯](./green-evidence.log) |
| 4、5 | 服务上报的命中按其原始摘要与状态归档，覆盖被取代的重试、无回执试次、无法绑定的历史试次和独立运行。同一证据同时命中本地与远端时，独立运行与冻结批次均保留原始 Diff 摘录。本地复核终态可重复读回。确认违规计入该臂失败，未决命中保留原效果分子。非迁移 MustPass 基线确认违规会触发 `BASELINE_MUSTPASS_FAIL`。 | [门禁红灯](./red-gate.log) · [同一命中追加红灯](./red-matching-hit.log) · [门禁绿灯](./green-gate.log) |
| 7 | 一个归档对象发生权限或连接错误时，后续任务仍完成扫描。对象恢复后，再次回扫补齐原命中。 | [归档与权限红灯](./red-access-archive.log) · [归档与权限绿灯](./green-access-archive.log) |
| 8 | 宿主已证实清单缺失时直接拦截，指针缺失、不可读或类型错误均不覆盖该观测。成本按配对双臂的整数总量做精确比较，测试含恰好下降或上涨 10% 及相差一个计量单位的反例。Wiki 使用旧字段和工具实际返回的 `wiki_page_id`、`version`，空白不能证明修订可比。普通 seed 保留审核，显式 reset 清理演示批次的审核字段并在同一事务重算到 `PENDING_REVIEW`，另一个已审核批次维持原结论。 | [清单红灯](./red-evidence.log) · [坏指针追加红灯](./red-absent-uris.log) · [清单绿灯](./green-evidence.log) · [成本、Wiki、演示红灯](./red-cost-wiki-seed.log) · [对应绿灯](./green-cost-wiki-seed.log) |
| 9 | 混合列表和单独查询生产命中时，来源任务必须同时满足调用方产品、项目授权。缺少来源任务的生产命中不可见，同名评测运行仍可内部读取。宿主对 `diagnose_then_handoff_with_cases` 正文的失败结论进入门禁，接口契约记录 E1 对齐责任。 | [边界红灯](./red-access-archive.log) · [边界绿灯](./green-access-archive.log) |

专项最终共 **51 项通过**。门禁 18 项、受控源码及扫描 18 项、成本与 Wiki 及演示重置 8 项、归档和访问范围 7 项。各日志首行记录通过 Makefile 执行的具体命令。

[本轮改动文件清单](./files.txt)

## 仓库校验

| 命令 | 观测结果 |
|---|---|
| `make arch-check` | 7 份导入契约和 7 项架构测试通过。Ruff、mypy（142 个源文件）与 ESLint 通过。[架构日志](./arch-check.log) |
| `make openapi` | OpenAPI 与前端类型生成成功，内容与本轮返工前一致。[生成日志](./openapi.log) |
| `make web-verify` | TypeScript 类型检查与 Vite 生产构建通过。[构建日志](./web-verify.log) |
| `make test PYTEST_ARGS='-rs'` | **626 passed, 1 skipped**，用时 431.22 秒。跳过项是需显式开启的 iCode 实机烟测。[最终全量日志](./test.log) |

补充两条运行入口的 Diff 摘录用例前，普通 `make test` 为 624 passed、1 skipped。[该次全量日志](./pre-excerpt-test.log)
