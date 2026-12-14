# 11d 第一次返工 · 嵌套进程清理与串行自检隔离

2026-12-13 · 基线 `main@061b5e5` · **in_review**，两项 P1 已修复并完成本地复验，等待三方复核。未提交 Git，未启动 11e。

## P1-1　中断时先让内层调度器回收进程

[修改前的回归测试](red.log) 中，外层返回 130 时四个登记 PID 仍有一个存活。其余三个已退出。原来的 `subprocess.run()` 在等待期间收到中断会终止内层调度器，调度器另起会话的工作进程因此可能失去父进程。

[自检辅助函数](../../../../backend/tests/parallel_runner/test_process.py) 现在用 `Popen` 显式持有调度进程。创建期间暂缓处理 SIGINT，拿到进程句柄后恢复原信号处理器。发生中断、超时或断言异常时，先向仍存活的调度器传 SIGINT，再读取诊断并等待它回收自己的工作进程，最后保留原异常向上抛出。辅助函数等待上限为 100 秒，给调度器原有的 90 秒清理窗口留出余量。如果调度器仍无响应，会明确报告清理未确认。

[新增回归](../../../../backend/tests/parallel_runner/test_nested.py) 在外层进程组收到 SIGINT 后立即检查两层调度器和两层工作进程。四个 PID 全部退出，内层清理时父 PID 仍是启动它的调度器。后续测试未启动，两层旧耗时文件不变。另一套独立运行器继续完成两个测试并退出 0。超时用例确认 `TimeoutExpired` 在清理完成后仍带原始超时时间。原有真实资源探针同时核对每套的两库两桶、同伴存活及工作库哨兵。详见 [30 项自检](green.log) 和 [原 13 项资源回归](runtime.log)。

另在两个隔离小项目中复用了独立审核包中的原始脚本，按审核方式向外层 `make test-parallel` 所在进程组发送 SIGINT。

| 探针 | 结果 |
|---|---|
| [延长等待](probe-nested.log) | 外层返回时内层调度器和工作进程均已退出，清理标记已写入。独立放行前的 4 次观察均一致。 |
| [原自检函数的四个中断时点](probe-observe.log) | 内层收集开始后 20、85、120、40 ms 发信号。12 条启动记录逐一匹配 12 条退出记录，均早于外层返回。没有父 PID 变为 1 的记录，返回时和 1.5 秒后均无存活进程。 |

信号验证覆盖终端前台进程组和直接向调度器发信号。只对 `make` 自身 PID 发信号的行为未改动，不能据此推断它会向整组转发。上述测试验证了正常取消及等待超时，没有强制挂住调度器 100 秒触发最后的强杀分支。

## P1-2　串行调用者的选项留在父进程

修改前分别设置 [PYTHONWARNINGS](red-PYTHONWARNINGS.log) 和 [PYTEST_PLUGINS](red-PYTEST_PLUGINS.log)，原有无服务自检均为 18 通过、6 失败。现在只在构造自检子进程的环境副本时移除 `PYTEST_ARGS`、`PYTEST_ADDOPTS`、`PYTEST_PLUGINS`、`PYTHONWARNINGS`，再应用当前反例明确传入的值。父进程环境保持原样，正式入口的参数保护未改动。[直接传入四类参数的拒绝日志](rejections.log) 包含有效的 `doctest` 和 `default` 值。

| 外层串行环境 | 审核最小复现 | 排除真实资源同伴用例 | 含真实资源的全部自检 |
|---|---:|---:|---:|
| 默认 | 1 通过 | 29 通过 | 30 通过 |
| `PYTHONWARNINGS=default` | 1 通过 | 29 通过 | 30 通过 |
| `PYTEST_PLUGINS=doctest` | 1 通过 | 29 通过 | 30 通过 |
| 两者同时设置 | 1 通过 | 29 通过 | 30 通过 |

[探针和环境矩阵复算](probe-audit.log) · [命令与复现步骤](commands.log) · [逐次原始输出与进程报告](evidence.zip)

## 本轮全量签收自测

| 命令 | 外层 real | 通过 | 跳过 | 警告 |
|---|---:|---:|---:|---:|
| [串行](serial.log) `/usr/bin/time -p make test PYTEST_ARGS='-vv -rs --durations=0 --durations-min=0'` | 1125.37 s | 1,116 | 1 | 0 |
| [无本地历史](cold.log) `/usr/bin/time -p make test-parallel` | 291.40 s | 1,116 | 1 | 0 |
| [使用上轮历史](warm.log) `/usr/bin/time -p make test-parallel` | 287.84 s | 1,116 | 1 | 0 |

串行完整重跑，pytest 耗时 1123.04 秒。部分专项与串行重叠。等待串行和专项结束后在同一台机器连续执行两次默认 6 进程全量，两轮均低于 360 秒。[机器配置](machine.log) 为 macOS arm64、10 核、16 GiB，Docker 4 vCPU、约 5.77 GiB，PG、Redis、MinIO 均健康。结论仅适用于本机。无历史复测时先将 `.local_runtime/parallel/times.json` 备份到另一个忽略目录，确认原路径不存在后连续执行表中两次并行命令。第二次启动前已逐字节校验历史来自第一次输出。

| 最慢三组 | 进程 | setup + call + teardown |
|---|---|---:|
| 无历史 · `tests/ticket11b/test_rework1.py` | w1 | 91.49 s |
| 无历史 · `tests/workbench/test_rework_seed.py` | w2 | 87.53 s |
| 无历史 · `tests/test_demo_seed.py::test_sync_after_seed_uses_ba_even_at_identical_timestamp` | w3 | 83.01 s |
| 使用历史 · `tests/workbench/test_rework_seed.py` | w2 | 92.28 s |
| 使用历史 · `tests/ticket11b/test_rework1.py` | w1 | 90.70 s |
| 使用历史 · `tests/test_demo_seed.py::test_sync_after_seed_uses_ba_even_at_identical_timestamp` | w3 | 80.39 s |

- 11c 的 1,087 个节点和返工前的 1,112 个节点全部保留。[本轮新增 5 项](rework-node-ids.txt)，[11d 累计新增 30 项](added-node-ids.txt)。全量清单 SHA-256 为 `5f5d26bf47d0571dbbcbb364f39d1646ff48560848457cb442f021ce4f24113c`。
- [逐节点对照](node-parity.tsv) 与 [复算明细](parity.log) 覆盖每轮全部 1,117 个节点及 3,350 条阶段记录，计划、收集、选择、执行重数一致。唯一跳过 `tests/contracts/test_agent_runtime.py::test_live_icode_zero_business_data`，原因 `BWD_RUN_LIVE_ICODE_SMOKE=1`。可在临时目录解压 [原始证据](evidence.zip)，复制本目录所有 `.log` 到同一目录，执行 `sh -e audit-command.log` 复算。
- [架构门禁](arch-check.log) 中 7/7 导入契约和 7/7 架构测试通过，Ruff、严格 mypy 188 个文件、ESLint 均通过。[行数及覆盖范围](source-lines.log) 包括全部 8 个 Python 文件，最长 230 行。
- [本轮改动](files.txt) 的代码仅涉及自检辅助函数和新增回归，运行器、串行入口、业务代码、依赖与锁文件均未修改。[工作区](worktree.log) 的两次正式计时前后状态、内容和文件权限指纹均一致。[保护路径](protected-zero-diff.log) 相对 061b5e5 无改动或新增。正式运行器的干净克隆验证沿用[初次交付记录](../worktree.log)，其中与串行同时运行的 380.18 秒仍作为资源争用风险保留。
