# 11f · Fast Development Feedback Loop（开发反馈循环加速，`chore/test`）

- **Milestone**: M4 · 工程效率，排在 [11e](./11e-incremental-backend-tests.md) 与 [12](./12-release-orchestrator-and-live-observation.md) 之间
- **Blocked by**: [11e 增量测试基础能力](./11e-incremental-backend-tests.md)。仅在 11e 三方签收且 [STATUS.md](./STATUS.md) 标记为 `done` 后开工。
- **Status**: `done`
- **Context to Read**: [AGENTS.md §5.1](../AGENTS.md)、[Makefile](../Makefile)、[当前使用说明](../docs/test-affected.md)、[11e 返工记录](../artifacts/acceptance/11e/rework-1/README.md)、[选例器](../backend/tests/affected/selection.py)、[业务映射](../backend/tests/affected/rules.py)、[11d 调度器](../backend/tests/parallel_runner/schedule.py)

## 目标与边界

让开发者在修改业务代码后，尽快得到能指导下一次修改的测试结果。沿用 `make test-affected`，默认按 **90 秒** 规划执行。增量结果只覆盖已执行的用例，可能漏掉间接回归。最终交付仍须通过全量验收。

11e 已提供 Git 差异、pytest 收集、依赖分析、业务映射、并行执行和报告。11f 负责改变选例优先级、控制耗时和减少无效全量回退。下面的规则适用于 11f 交付版，11e 的原始证据单独保留。

## 开发要求

### 1. 先确定必跑项，再按预算补充

从当前 pytest 清单中按完整 node ID 去重，保留全部命中原因。优先级用于决定选哪些测试，进程内仍按 11d 的收集顺序执行。

| 优先级 | 用例来源 | 选例规则 |
| --- | --- | --- |
| P0 | 新增、修改、重命名后的测试文件，含未跟踪文件及所有参数变体 | 当前可收集节点全部必跑 |
| P0 | 同一工作区、同一分支键下未解决且仍可收集的失败节点 | 全部必跑，即使本次修改位置不同 |
| P1 | 修改模块对应的单元测试、显式指定的关键契约和 ANTI 回归 | 必跑，维护可审查的模块与测试映射 |
| P2 | 直接依赖修改模块的测试、已知夹具消费者 | 优先补充 |
| P3 | 相关业务集成、跨域调用及其他冒烟测试 | 按剩余预算补充 |

- 使用 11d 全量成功运行的耗时历史与默认估值，按实际 worker 数和各 worker 中最大的预计累计耗时估算总时长，计入收集与启动开销。相同输入产生相同计划。耗时历史缺失或损坏时使用默认估值并记录原因。
- P0/P1 超出预算时仍完整执行，报告超预算原因。只在启动前取舍可选项，禁止中断已选用例来满足时限。增量运行不写全量计时历史，不缓存通过结果。

#### 本地失败记录（last-failed）

- 默认写入当前工作区根目录下受 [Git 忽略](../.gitignore) 的 `.local_runtime/affected/last-failed.json`。各工作区和隔离副本独立读写，即使分支和提交相同也不共享记录。
- 普通分支使用完整引用 `refs/heads/<分支名>` 作为键，同一分支提交后沿用记录。detached HEAD 使用 `detached:<HEAD 完整提交 SHA>`，仅在同一提交上复用。即使该提交也是 `main` 的分支头，两者仍独立。无分支名时正常运行，禁止回填默认分支。仅用 `BASE_REF` 计算差异，不参与分支键。
- 每次只更新当前键下的记录。首次无历史时正常选例。仅记录本地 `make test-affected` 实际失败的完整 node ID，复测通过后移除，消失的 ID 单独报告。跳过、空运行、收集失败或中断不能清除未解决失败。

### 2. 控制回退范围

- 保留 `HEAD`、`BASE_REF` 合并基线、暂存、未暂存、未跟踪及改名两侧的差异语义。干净或仅命中已知文档白名单时，沿用 `NO_APPLICABLE_CHANGES`，退出 0、零执行、无通过结论，保留待复测记录。夹具 Markdown 属于有效输入。
- 普通业务修改不得仅因反向依赖到达 facade、`bootstrap.py` 或应用工厂就触发全量。优先选择直接消费者和业务映射。保留相关契约与 ANTI-01～03 覆盖。修改 `pattern_titles` 时必跑 [11e 图谱清单](../artifacts/acceptance/11e/rework-1/graph-selection.tsv) 中标为 `required=1` 的 9 项。修改 `check_output_spec` 时必跑 [S8 合并检查](../backend/tests/workbench/test_s8_merged_checks.py) 和 [ANTI-01](../backend/tests/integration/test_anti_01.py)。
- 间接经过根 `conftest.py`、未映射入口、失效映射目标或其他影响不明的情况，均按告警处理。除非同时命中下列高风险条件，否则不触发 `FULL_FALLBACK`。在控制台和报告中逐项说明原因，保留必跑项，补充能确定的模块测试和固定的核心冒烟测试。无可运行候选时返回非零，禁止将有效改动报告为空或通过。
- 将 `FULL_FALLBACK` 限定为可列举的高风险情况，例如直接改动共享模型、迁移、全局设置、根测试设施或运行器，以及无法解析 Git 基线。混合改动保留全量触发原因。不得为了缩小范围删除、隐藏或暂存用户文件。
- 带路径的 HTTP `base_url`、工厂返回对象注册、模块内反射、跨测试文件注册插件作为 P2 已知局限记录，单独漏选这类间接调用不阻塞 11f 签收。无需穷举动态语法。暂不引入运行时覆盖索引、额外依赖、第二套调度器或 CI 改造。

#### 11e 既有自检的处理

实施 11f 时，允许同步更新 [backend/tests/affected/](../backend/tests/affected/) 中与上述新策略直接冲突的 11e 断言。保留原场景，将冲突的强制全量断言改为核对告警原因、必跑项、模块测试和核心冒烟的实际执行。保留仍适用的静态依赖分析、图谱覆盖、失败传播和直接修改全局设施的全量回退断言。不得删除或跳过冲突用例，`artifacts/acceptance/11e/` 下的原始证据保持不变。

### 3. 让结果可核对

控制台简报区分子集、全量回退、无适用变更和失败，给出报告路径。子集通过时明确提示仍需全量验收。`.local_runtime/affected/run-*/report.json` 记录基线、变更、预算、预计与实际耗时、各优先级数量、已选 ID 及理由、未选数量及原因、失败复测、回退或告警、实际结果与跳过原因。

沿用 11d 的收集、进程隔离、失败传播、逐节点核对及资源清理。断言失败、收集错误、worker 崩溃、清理失败、漏跑、重复或意外执行均返回非零，保留诊断和已完成的部分结果。

## 验收标准

| 指标 | 通过条件 | 核对方法 |
| --- | --- | --- |
| 局部改动反馈耗时 | **P90 ≤ 90 秒** | 下述 10 次外层 `real` 升序第 9 项，含收集、分析、执行、清理和报告 |
| 局部改动全量回退率 | **≤ 10%** | 10 次中至多 1 次全量。实际选中全部节点也计入，无论标签如何 |
| 变更测试执行率 | **100%** | 本次所有新增、修改及改名后可收集的测试节点都执行一次 |
| 失败用例复测率 | **100%** | 下次存在有效改动时，上轮未解决且仍可收集的失败节点全部执行 |
| 历史回归检出率 | **≥ 80%** | 下面 5 个独立缺陷中，至少 4 个由增量子集实际检出 |
| 执行完整性 | **100%** | 正常结束时执行清单与选中清单逐 ID、次数一致，意外执行为 0。故障注入必须正确报错 |

### A. 典型业务改动计时

在隔离副本固定 11f 待验收代码为基线，使用健康的本地服务、默认 6 个 worker 和一致的耗时历史。每个场景只在指定函数内做一处等价代码改动，独立运行 `/usr/bin/time -p make test-affected`。预先保存差异和预期相关测试 ID，每个场景至少执行一个预先确认的相关业务测试。

| 领域 | 单独计时的改动点 |
| --- | --- |
| Collector | `report.parse_report`、`ingest._execution_utc` |
| KB | `graph_query.expand`、`search.search` |
| Evaluation | `output_spec_validator.check_output_spec`、`archive.scan`、`batches.read` |
| Workbench | `facade.pattern_titles`、`Workbench.run_week`、`weekly.sample` |

固定样本后依次运行，记录全部结果、机器配置和资源争用。10 个场景都须成功执行相关测试，全量和超预算样本照计。禁止为计时样本硬编码选例捷径，禁止用静态计划、预估时长或最快一次代替实跑。可用 11e 基线在同一组差异上的选例计划比较回退次数，单独标注模拟值。

### B. 历史缺陷回放

复用 [07 的失败记录](../artifacts/acceptance/07/rework/red.log) 和 [11c 的回归对照](../artifacts/acceptance/11c/rework-1/regressions.log)。每个缺陷独立注入到隔离副本的业务代码，打分前固定触发节点、环境和预期失败原因。

| 历史问题 | 既有测试文件及目标函数 |
| --- | --- |
| KB 读取超时后仍计费 | [test_tool_budget.py](../backend/tests/kb/test_tool_budget.py) · `test_over_deadline_read_rolls_back_usage` |
| 采集执行时间缺时区 | [test_collector.py](../backend/tests/ticket11c/test_collector.py) · `test_rework1_naive_execution_time_is_utc_for_binding_and_storage` |
| 归档重试重复读取成功对象 | [test_collector.py](../backend/tests/ticket11c/test_collector.py) · `test_rework1_same_transaction_retry_reads_only_failed_tail` |
| 下调抽检上限后仍保留超额未评分项 | [test_operations.py](../backend/tests/ticket11c/test_operations.py) · `test_rework1_lower_per_skill_cap_preserves_grades_and_priority` |
| 未冻结评测臂错误接受 KB 来源 | [test_snapshot.py](../backend/tests/ticket11c/test_snapshot.py) · `test_rework1_unfrozen_arm_rejects_any_bwd_source` |

表 B 的 5 个缺陷必须通过通用的模块归属、依赖关系或业务映射规则选例。表中目标函数和节点 ID 仅用于定向验证与判分。禁止在选例器或映射表中按目标测试函数名、节点 ID、特定缺陷或补丁特征硬编码命中。每次检出须能从报告追溯到变更路径和适用规则。

用定向 `make test PYTEST_ARGS='...'` 确认注入前通过、注入后按预期失败。相同差异下，首次 `make test-affected` 选中目标并因该缺陷失败才计检出。每个缺陷只计一次，参数变体不重复计分。隔离各样本的失败历史，禁止通过修改测试、预填失败记录或全量回退获得检出分。保留所有漏检及原因。

### C. 必跑与执行保障

- [x] 先写失败测试。覆盖未跟踪参数化用例、改名、混合差异、分支基线、重复命中、无历史、必跑项超预算和可选项取舍。
- [x] 实跑失败、无改动、改动其他模块、复测通过的连续过程，核对失败记录的保留、复测与清除。覆盖失效 ID、分支切换及同分支同提交的两个独立副本。
- [x] 在隔离仓库中依次切换 `main`、同提交的 detached HEAD、另一提交的 detached HEAD 并切回。分别让不同节点实际失败，验证失败复测只读取当前键，切回后原记录仍在，状态文件不出现在 Git 变更中。
- [x] 分别验证间接经过根夹具、未映射入口、失效目标时的告警和实际选例。直接修改全局设施时仍须全量回退。用微型隔离仓库覆盖未知改动、无可用测试、收集失败、worker 异常和清理失败。
- [x] 运行前后核对 Git 状态、用户已有改动及全量耗时文件。所有实验在隔离副本中进行，临时材料放入 `.local_runtime/`。

## 交付件与签收

1. **实现与测试**。交付 `make test-affected` 的选例、预算、失败记录和报告改动及回归测试。复用 11d/11e，保持业务代码、契约、迁移、前端和锁文件零改动。手写文件 ≤ 350 行。
2. **使用说明**。更新 [docs/test-affected.md](../docs/test-affected.md)，写明必跑和可选规则、失败记录路径及分支键、历史失效处理、回退条件、已知漏检、报告示例和正式验收入口。
3. **可复核证据**。在 `artifacts/acceptance/11f/` 归档以下材料，可将原始日志和 JSON 打包并从报告链接。
   - `README.md`、`files.txt`、`commands.log`。记录基线、改动、环境、命令、通过与跳过数、跳过原因、六项指标实测值和结论。
   - `latency.tsv`、`regressions.tsv`。逐场景列出差异、预期与实际节点、运行模式、耗时、结果、回退或漏检原因。表 B 另列命中规则或依赖链，附可重放补丁、选例报告和 worker 记录。
   - 红绿测试日志、11e 冲突断言调整说明、失败复测与分支键及副本隔离证据、异常退出证据、`worktree.log`、`source-lines.log`、`protected-zero-diff.log`，以及架构检查和最终全量记录。
4. **最终门禁**。通过 `make arch-check` 和 [AGENTS.md §5.1](../AGENTS.md) 规定的全量验收。默认在最终代码上执行一次 `make test-parallel`。同一状态和目的下已有符合 §5.1 的成功全量回退可复用。子集和空跑均不具备签收资格。涉及并行运行器、共享夹具或资源隔离时补做串并行对照。无需例行重复冷、热跑。
5. 完成后同步本票和 [STATUS.md](./STATUS.md) 为 `in_review`，记录准确命令、结果及证据路径，等待三方签收。禁止自行标为 `done` 或启动 12。

## 2026-12-14 本地验收交接

基线为 `main@259ee03`。改动限于 `backend/tests/affected/` 中的选例、规则、预算、本地失败记录、报告和测试，以及使用说明、验收材料和本票状态。保留 11e 全部 1,201 个测试 ID，新增 21 项。受保护路径及 11e 原始证据零差异。

- [表 A](../artifacts/acceptance/11f/latency.tsv) 10 次 `/usr/bin/time -p make test-affected` 均通过预定节点，外层 real 第 9 项 59.00 秒，实际全量 0/10。[表 B](../artifacts/acceptance/11f/regressions.tsv) 5 个独立缺陷全部由通用模块映射在首次增量子集检出。B02 至 B05 回放实际超过规划时间，未中断已选节点。
- [C 节明细](../artifacts/acceptance/11f/c-runs.tsv)及[正式入口复测](../artifacts/acceptance/11f/cli.log)合计变更测试 53/53、失败复测 8/8。A、B、C 和 CLI 正常完成的已选节点合计 9,272/9,272，11 次异常注入均非零退出。空跑按零执行核算。
- `d=$PWD/.local_runtime/11f`。专项 `make test PYTEST_ARGS="-svv --tb=short -p no:cacheprovider --basetemp=$d/targeted-tmp tests/affected tests/parallel_runner"` 135 passed。`make arch-check` 通过。最终一次默认 `make test-parallel` 外层 553.29 秒，1,221 passed、1 skipped、0 warnings，1,222 项逐例一致且资源清理完成。唯一跳过是未开启 `BWD_RUN_LIVE_ICODE_SMOKE=1` 的可选实机烟测。
- [验收报告](../artifacts/acceptance/11f/README.md)、[命令](../artifacts/acceptance/11f/commands.log)、[改动文件](../artifacts/acceptance/11f/files.txt)、[原始记录与复核脚本](../artifacts/acceptance/11f/evidence.zip)。待三方签收，未提交 Git，未启动后续工单。

## 2026-12-14 第 1 轮返工交接

基于 `main@259ee03` 的原工作区修复 4 项 P1，仍为 `in_review`。完整路径按 NFC 比较并保留 pytest 原始 ID。明确映射的契约提前选中，基线和当前源码分别隔离坏文件。worker 逐阶段同步落盘，汇总时交叉核对执行阶段及报告，崩溃后恢复已确认失败，异常运行不清除历史失败。

- [专项结果](../artifacts/acceptance/11f/rework-1/targeted.log)共 150 passed。新增 15 项对照在旧实现上有 12 项失败。真实 API 与坏脚本混合变更仍完整执行 10 项 P1 错误契约并暴露回归。
- [表 A](../artifacts/acceptance/11f/rework-1/latency.tsv) 10 场景 `/usr/bin/time -p make test-affected` P90 58.06 秒，0/10 全量回退。[表 B](../artifacts/acceptance/11f/rework-1/regressions.tsv) 5/5 由首次增量子集检出。原口径变更执行 53/53、失败复测 8/8、完整性 9,272/9,272，加上返工新增场景后为 91/91、21/21、9,865/9,865。
- `make arch-check` 通过。设置 `d=$PWD/.local_runtime/11f-r1` 后，`make test PYTEST_ARGS="-vv -rs --durations=0 --durations-min=0 -p no:cacheprovider --basetemp=$d/serial-tmp"` 与 `make test-parallel` 分别用时 1486.47、325.61 秒，均 1,236 passed、1 skipped、0 warnings，唯一跳过为可选 live iCode 烟测。[1,237 个节点及每轮 3,710 个阶段逐项一致](../artifacts/acceptance/11f/rework-1/node-parity.tsv)。
- [返工报告](../artifacts/acceptance/11f/rework-1/README.md) · [命令与退出码](../artifacts/acceptance/11f/rework-1/commands.log) · [改动清单](../artifacts/acceptance/11f/rework-1/files.txt) · [原始证据和离线核验](../artifacts/acceptance/11f/rework-1/evidence.zip)。保护路径及 11e、11f 原始证据未改动，未提交 Git，未启动后续任务。

## 2026-12-14 第 2 轮收尾返工交接

在第一轮未提交工作区上收尾，基线 `main@259ee03`，保持 `in_review`。变更限于选例器、共用目标解析、12 项回归、增量说明、本票和状态表及[本轮验收包](../artifacts/acceptance/11f/rework-2/README.md)。

- P1-05 在 macOS 真实复现。大小写改名并修改内容后，改名前后路径指向同一文件。按文件系统身份核对拼写后，变更节点从 [0/31](../artifacts/acceptance/11f/rework-2/case-pre.log) 恢复至 [31/31 P0](../artifacts/acceptance/11f/rework-2/case-post.log)，两个故意失败变体都以原始 ID 记录。
- P1-06 统一 RULES、OWNERS、CONTRACTS 的逐项解析和失效告警。[真实 Collector 改名](../artifacts/acceptance/11f/rework-2/mapping.log)保留其他必跑项和冒烟，未触发全量。[正式红灯](../artifacts/acceptance/11f/rework-2/red.log) 11 失败、1 通过。[聚焦绿灯](../artifacts/acceptance/11f/rework-2/focused.log) 27 通过，含第 1 轮全部 15 项。
- [表 A](../artifacts/acceptance/11f/rework-2/latency.tsv) 10 次 `/usr/bin/time -p make test-affected` P90 53.04 秒，0/10 全量。[表 B](../artifacts/acceptance/11f/rework-2/regressions.tsv) 5/5 首次子集检出。含两轮对照的变更执行 135/135、未解决失败复测 21/21、执行完整性 10,667/10,667。六项均为本轮实测。
- `d=$PWD/.local_runtime/11f-r2`。运行 `make test PYTEST_ARGS="-svv --tb=short -p no:cacheprovider --basetemp=$d/targeted-tmp tests/affected tests/parallel_runner"` 162 passed。`make arch-check` 通过。共享执行与隔离未变，按 §5.1 仅执行一次 `make test-parallel`，281.86 秒，1,248 passed、1 skipped、0 warnings。唯一跳过为未设置 `BWD_RUN_LIVE_ICODE_SMOKE=1` 的可选实机烟测。1,249 节点逐例一致，清理完成。
- [命令](../artifacts/acceptance/11f/rework-2/commands.log) · [改动清单](../artifacts/acceptance/11f/rework-2/files.txt) · [核验](../artifacts/acceptance/11f/rework-2/audit.log) · [原始记录](../artifacts/acceptance/11f/rework-2/evidence.zip)。保护路径和前轮证据均未改动，未提交 Git，等待三方最终签收。
