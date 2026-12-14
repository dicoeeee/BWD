# 11d 后端全量并行测试验收

> **当前交付为[第一次返工](rework-1/README.md)**。嵌套中断和环境隔离两项 P1 已完成本地复验，当前全量 1,116 通过、1 跳过、零警告，两次并行 291.40 和 287.84 秒。以下保留初版记录。

2026-12-13 · `main@061b5e5fe008cc2c5aee9cf7706b9b06fc82ccf6` · **in_review**，等待三方验收。没有提交 Git，未启动 11e。

## 结论

六进程默认入口两次外层计时都在 360 秒内。以现有串行全量为签收依据，逐项核对完整的收集和执行结果。原有 1,087 个 ID 全部保留，新增 [25 项自检](added-node-ids.txt)。两个计时回合均无漏项、重复、额外节点、结果差异或警告。

| 实跑命令 | 外层 real | 通过 | 跳过 | 证据 |
|---|---:|---:|---:|---|
| `/usr/bin/time -p make test PYTEST_ARGS='-vv -rs --durations=0 --durations-min=0'` | 1,357.38 s | 1,111 | 1 | [逐项串行日志](serial.log) |
| `/usr/bin/time -p make test-parallel`，无本地历史 | 308.73 s | 1,111 | 1 | [首次](cold.log) |
| `/usr/bin/time -p make test-parallel`，读取首次实测 | 297.07 s | 1,111 | 1 | [第二次](warm.log) |

两次并行测试连续执行，均计入收集、启动、调度、执行、资源和临时树清理、汇总与写入耗时。机器为 macOS arm64，10 核、16 GiB，Docker 4 vCPU、约 5.77 GiB。PG、Redis、MinIO 在计时开始前均健康。[机器与依赖](machine.log) 记录了原始配置。这些计时仅适用于本机。串行 pytest 用时 1,355.02 秒，期间另有一次独立克隆的隔离验证，故不据此计算加速倍数。

| 最慢的三组 | 进程 | setup + call + teardown |
|---|---|---:|
| 无历史 · `tests/ticket11b/test_rework1.py` | w1 | 103.76 s |
| 无历史 · `tests/workbench/test_rework_seed.py` | w2 | 100.06 s |
| 无历史 · `tests/test_demo_seed.py::test_sync_after_seed_uses_ba_even_at_identical_timestamp` | w3 | 97.22 s |
| 使用历史 · `tests/ticket11b/test_rework1.py` | w1 | 94.83 s |
| 使用历史 · `tests/workbench/test_rework_seed.py` | w2 | 94.09 s |
| 使用历史 · `tests/test_demo_seed.py::test_sync_after_seed_uses_ba_even_at_identical_timestamp` | w3 | 87.47 s |

### 未关闭的性能观察项

在不创建提交的前提下，另用 `git clone --local --no-hardlinks` 取干净的 061b5e5，在克隆根目录用 `make -f "$r/Makefile" test-parallel` 加载开发中的运行器。克隆中只含原始 1,087 个测试，运行前后 Git 状态均为空。与串行并发时 [实测 380.18 秒](clean.log)，超预算 20.18 秒。最早结束与最晚结束的进程分别耗时 218.08 和 367.30 秒。最晚进程同时承担了 97.41 秒的 Ticket 11b 回归和 91.25 秒的全历史同步。根据这次全量成功记录校准初值，并把私有临时树的释放移到各进程结束时。正式两轮均在串行退出后执行，覆盖含 11d 自检的当前工作区。与其他全量任务争用本机资源时仍有超时风险。

### 执行顺序问题及修复

校准后第一次在当前工作区启动并行测试，外层 314.16 秒，[一个约束用例失败](order-failure.log)，返回 2，未写入本地耗时，未开始第二轮。按耗时重排同进程的用例让评测先写入会话级 `migrated` 库，约束用例的单行查询读到了多行。只跑相关两个文件就能复现，[逆序 18 通过、1 失败](order-red.log)，[原序 19 通过](order-green.log)。修复保留了按耗时分配进程的算法，各进程按原始收集顺序执行，汇总也校验此顺序。串行全量在发现顺序问题前完成。修复仅涉及并行进程及其报告校验。修复后重跑架构、专项、收集和连续两次计时，首轮分配清单与失败轮逐字节一致。串行入口、被测代码、夹具和断言均未改动。失败轮的报告和前后快照保存在压缩包 `order-failure/`。

## 运行与复测

- `make test` 仍串行，签收时运行全量。定位问题可用 `make test PYTEST_ARGS='tests/runtime'`。并行入口只跑全量。用 `make test-parallel TEST_WORKERS=2` 指定并发上限。依赖使用仓库原锁定环境，需健康的本地测试服务和包含历史提交的 Git 仓库。
- 先取消外部 pytest 选项。要复现无历史运行，在没有其他并行作业写入本检出目录时，执行下列命令。旧耗时文件会保留在单独的忽略目录。两个正式回合的前后检查可在 [命令记录](commands.log) 中复核。

```sh
unset PYTEST_ARGS PYTEST_ADDOPTS PYTEST_PLUGINS PYTHONWARNINGS TEST_WORKERS
history_file=.local_runtime/parallel/times.json
if test -f "$history_file"; then
    backup=$(mktemp -d .local_runtime/11d-history.XXXXXXXX)
    mv "$history_file" "$backup/times.json"
fi
/usr/bin/time -p make test-parallel
/usr/bin/time -p make test-parallel
```

- 每次在 `.local_runtime/parallel/run-*/` 下新建收集目录和各进程目录，禁用 pytest 缓存。每个进程保留 `assigned.json`、`process.json`、`pytest.log` 和 `report.json`。后者记录收集、选择、各阶段结果、时长、跳过原因、警告和清理结果。汇总通过后才用原子替换刷新本地 `times.json`。
- 每次从 pytest 重新发现所有用例。按文件分组，单列三条全历史播种用例。按预计总时长降序，依次分给累计负载最小的进程。首次估值采用干净克隆中各文件的每例平均秒数，保留与每例 0.15 秒的默认值合计相差至少 3 秒的文件，另给新进程自检每例 1 秒。完整历史三例独立估值。历史记录只参与分配，过期 ID 不参与收集，缺失与非法估值回落到初值。
- 进程使用独立 pytest 会话和 10a 的迁移模板、临时库、MinIO 桶、Git 副本及登记表。中断停止新分配，将 SIGINT 发给持有夹具的进程，等待其退出并复查登记名称。对异常退出、残留进程组或清理逾时给出非零状态和诊断。进程被强制杀死且没有完成报告时，清理结果标为未确认。

## 核验索引

- [逐节点对照](node-parity.tsv) · [复算和进程耗时](parity.log) · [原始报告与快照](evidence.zip) · [压缩包索引](evidence-index.txt)。已解压证据并重算，汇总、逐节点表和新增清单三份输出逐字节一致。独立复核程序读取原始串行日志和进程 JSON，分别用计数器核对计划、收集、选择、执行和阶段。正式串行与两次并行各有 3,335 条阶段记录。[复算命令](audit-command.log) 可在临时目录中对解压后的快照和四份实跑日志复算。唯一跳过为 `tests/contracts/test_agent_runtime.py::test_live_icode_zero_business_data`，原因是 `BWD_RUN_LIVE_ICODE_SMOKE=1`。串行秒数按 pytest 展示精度相加。
- 11c 以排序后的 UTF-8 ID 每行加 LF，SHA-256 为 `7af042976e2ca0271bfd89bb571982dbd2d665a6386d6b14db23562e3428415e`。当前 1,112 项为 `633fa7add3c72b6443baad33f9bd28975ba232048ce363eaa12bc358f1f18479`。
- [先红](red.log) 20 项失败，首轮同一批 20 项转绿见压缩包 `dev.log`。补充收集错误、进程崩溃、意外跳过、警告和 teardown 失败后，`make test PYTEST_ARGS='-svv tests/parallel_runner'` [25 项通过](green.log)。含特殊字符 ID、过期与无效权重、重复与遗漏抵消、失败进程与成功同伴、退出码为零但报告截断、失败后历史不变等反例。[入口参数拒绝记录](rejections.log)。
- [中断与资源日志](green.log) 中两套真实运行器同时各持有两库两桶。SIGINT 后一方退出 130，子进程退出 2，逐名确认已清理。另一方仍能读库和对象，正常退出 0 后同样清空。两个进程组均消失，独立模拟工作库哨兵仍为 42。沙箱内首次连本地服务报权限错误，放行回环地址后使用原服务运行，最终 `make test PYTEST_ARGS='tests/runtime'` [13 项通过](runtime.log)。完整历史对应的 3 个测试在各次全量中均通过。
- [架构](arch-check.log) · [行数和类型覆盖](source-lines.log)。`make arch-check` 的导入契约 7/7、架构测试 7/7、Ruff、严格 mypy 187 个文件和 ESLint 全通过。新增 7 个 Python 文件均在 350 行内，未扩大到无关的旧测试。
- [工作区状态](worktree.log) · [保护范围](protected-zero-diff.log) · [改动清单](files.txt)。两次正式运行的 Git 状态逐字节相同，既有未跟踪文件原样保留，工作区文件内容与权限指纹也一致。核对后才复制证据。后端业务源码、契约、迁移、前端和锁文件相对起点无改动或未跟踪新增。没有数据库、HTTP 或页面变更。
