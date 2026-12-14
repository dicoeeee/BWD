# 11e 后端增量测试验收

2026-12-13 · `main@e6fb2620f85d8e35bafddcaf4e20872ef1571e19` · **in_review**，等待三方验收。

仅改动测试工具、Makefile 和文档。没有提交或暂存 BWD 改动，未启动 12。[使用说明](../../../docs/test-affected.md) · [工单](../../../tasks/11e-incremental-backend-tests.md) · [改动清单](files.txt) · [精确命令](commands.log) · [原始快照与复算脚本](evidence.zip)

## 只改图谱标题的实测

在独立的 11d 克隆里只改 `pattern_titles` 的一行，将返回的标题替换为固定错误值。先跑完整 11d，再在相同工作树上跑增量。随后恢复正确标题，保留一对不改变语义的括号作为局部差异，在同一修复版上再次对照两种命令。逐对比较了 Git 差异和 pytest 清单。未改开发工作区的产品文件。

| 隔离场景 | 外层 real | 选中 / 总数 | 结果 |
| --- | ---: | ---: | --- |
| 注入故障，全量 | 635.35 s | 1117 / 1117 | 1111 通过，5 失败，1 跳过 |
| 注入故障，增量 | 32.92 s | 33 / 1117 | 28 通过，同样 5 项失败 |
| 恢复后，增量 | **23.95 s** | **33 / 1117** | 33 通过，低于 90 s |
| 恢复后，全量 | 329.02 s | 1117 / 1117 | 1116 通过，1 跳过 |

两轮都选中相同的 33 项。全量的 5 个失败全部在子集内复现，包括 11c 的 4 个图谱断言用例和 Workbench 的软合并回放。每轮子集与全量里的对应节点结果完全一致。零漏跑、重复执行、意外执行和警告。唯一的默认跳过项是可选 live iCode 烟测，原因 `BWD_RUN_LIVE_ICODE_SMOKE=1`。该项不在图谱子集内，在全量及全量回退中逐次核对。

两侧都追到 `workbench.facade.pattern_titles → apps/api/kb_tools.py → POST /api/v1/kb/tools/graph`。工单要求的 9 项全部选中，含两个 KB 生命周期参数变体。另有契约测试和通过路由字面量发现的 HTTP 测试。恢复后按 `/usr/bin/time -p make test-affected` 计入收集、分析、执行、清理、报告。收集进程 1.54 s，最慢 worker 20.95 s。最慢两组是 KB 快照组合 18.71 s 和种子工具烟测 17.97 s。

[复算摘要](graph-compare.log) · [故障报告](broken-selected.json) · [恢复报告](fixed-selected.json) · [故障逐例对照](broken-comparison.tsv) · [恢复逐例对照](fixed-comparison.tsv)

隔离克隆没有提交 11e 实现。通过 `MAKEFILES` 仅加载新增目标，调用本工作区的增量入口，使用克隆内独立锁定环境及 11d 原始全量入口。由此用于对照的 1117 项与签收清单一致。下文的 1172 项来自实际开发工作区，包含新增 55 项。故障全量运行期间存在其他高 CPU 任务，后段与串行测试重叠。恢复后的全量、回退与串行也有重叠。正式并行计时在这些任务完成后单独运行。

## 全量回退和失败传播

- [反向依赖](reverse-check.log) 仅调整 `check_output_spec` 内的括号。沿 Evaluation 门面显式导出到 `workbench._internal.s8_checks`，7 个合并包检查和 14 个 ANTI-01 用例均有对应路径及规则。经 S8Runner、Workbench 门面、bootstrap 到根 `conftest.py` 时触发 `ROOT_FIXTURES`。全量 1116 通过、1 跳过，366.02 s。此项覆盖全部用例，没有局部提速。
- [原生 make test-affected](native-check.log) 因 Makefile、运行器和选择规则本身变化而回退，原有未跟踪文件也完整计入。实际 1171 通过、1 跳过，338.72 s。使用全量历史估算，运行前后历史 SHA-256 相同。所有增量产物都在各自克隆或工作区的 `.local_runtime/affected/` 下。
- [命令探针](probes.log) 用临时 Git 仓库和真实 11d 进程核对新增路由、已注册文件中的新任务、入口改名、受影响及移除的旧入口、失效目标与有效目标并存、Markdown 输入。每个回退均实际执行 2/2 项。断言失败、worker 退出 28、收集错误均非零，且保留原始诊断。强退的 worker 未产生终态报告，明确记录 `cleanup unconfirmed`，该探针只运行无服务的小测试。其他正常退出的 worker 逐个检查数据库、桶、临时目录及进程组。
- 干净与纯文档分别返回 `NO_APPLICABLE_CHANGES`、`reason=clean` 和 `reason=docs_only`，均退出 0、零选择、零执行、无收集/worker、无通过结论。已提交的代码变化经 `BASE_REF` 被选中。在隔离克隆中将文档与名称含空格的未跟踪参数测试混合，只运行了新增的 2/1119 项。完整 JSON 见压缩包。

## 正式门禁与 11d 一致性

| 命令 | 结果 |
| --- | --- |
| [make arch-check](arch-check.log) | 7/7 导入契约、7/7 架构测试、Ruff、严格 mypy 198 个文件、ESLint 全通过 |
| [make test PYTEST_ARGS='-svv tests/affected'](green.log) | 55 passed，覆盖 Git 分支与索引、双侧符号、间接调用、保守扩大范围、循环、夹具和失败处理 |
| [串行 make test](serial.log) | 外层 1870.79 s，pytest 1866.93 s，1171 passed, 1 skipped, 0 warnings |
| [无历史 make test-parallel](cold.log) | 默认 6 进程，外层 **301.69 s**，1171 passed, 1 skipped, 0 warnings |
| [有历史 make test-parallel](warm.log) | 默认 6 进程，外层 **291.21 s**，1171 passed, 1 skipped, 0 warnings |

串行实际命令为 `/usr/bin/time -p make test PYTEST_ARGS='-vv -rs --durations=0 --durations-min=0'`。并行计时先将旧历史移至忽略目录留存，连续运行两次 `/usr/bin/time -p make test-parallel`，第二次读入第一次全量成功生成的 1172 项历史。两次均在 360 秒内。最慢组和逐进程时间见[复算记录](parity.log)。[主机配置](machine.log)为 Apple arm64、10 核、16 GiB，Docker 4 核、约 5.8 GiB。[计时环境](measure-machine.log)为本机结果，不能推断共享 CI 的耗时。

[逐节点对照](node-parity.tsv)保留 1117 个 11d 节点，另列[新增的 55 项](added-node-ids.txt)。三次逐例结果、跳过原因、进程内顺序和 3515 个执行阶段均核对通过。未改正式串行签收要求。

## 先写测试、再实现与范围核查

[首次红灯](red.log)因模块尚未实现而无法收集。后续新增反例捕获了重导出模块别名、动态导入别名、图谱新调用方和修改范围外的反射调用漏选，[修复前 4 项失败](extra-red.log)，[修复后 55 项全绿](green.log)。中间一次误用不符合默认发现规则的 `test new.py`，改为 `test_new case.py` 后在真实收集下验证空格与参数 ID。早期日志及两个文件重命名路径的回归证据一并保留。

[工作区检查](worktree.log)对照每轮前后的 `git status --porcelain=v1 --untracked-files=all`，归档前再次核对。原有 132 条未跟踪记录均保留，未纳入改动清单。原生增量及冷、热全量另核对文件内容和模式。[行数](source-lines.log)覆盖本工单全部手写改动，均不超过 350 行。[保护范围](protected-zero-diff.log)核对 HEAD、暂存区和未跟踪文件，产品源码、数据库迁移、契约、前端及锁文件零改动。选择工具采用静态分析，新增业务分发方式需同步维护测试映射。未增加依赖、变更 CI 或开发 12。
