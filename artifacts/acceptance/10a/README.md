# 工单 10a · 后端测试耗时与验收记录

全量 `make test` 外层墙钟从 **713.89 秒降到 413.53 秒**，节省 300.36 秒（42.1%）。按 pytest 阶段累计，工作台节省 127.07 秒、KB 节省 83.28 秒、评测节省 65.84 秒。本次实测高于 150 秒的挑战目标。

基线采自干净的 `main@ee7f68561fcaa2e2ef9a975d79664c509a08cb1e`。相对工单 10 签收点 `32a4c80`，这次计划提交只改了文档。两次全量运行使用同一检出目录、锁定环境、本机 PostgreSQL 和 MinIO，均为单个外层 pytest 进程。新增的并发自检会启动两个子进程，其开销计入优化后的墙钟。

## 全量结果与逐例核对

| 指标 | 基线 | 优化后 |
| --- | ---: | ---: |
| 收集的唯一 node ID | 773 | 783 |
| 通过 / 跳过 | 772 / 1 | 782 / 1 |
| pytest 总耗时 | 711.64 s | 411.44 s |
| 外层 `make test` 墙钟 | 713.89 s | 413.53 s |

逐项对照结果为 **773 个基线节点保留、0 个丢失、0 个结果变化**。新增的 10 条在对照表中单列为 `ADDED`。

唯一跳过是 `tests/contracts/test_agent_runtime.py::test_live_icode_zero_business_data`，pytest 给出的原因为 `BWD_RUN_LIVE_ICODE_SMOKE=1`。对照程序同时核对收集结果、实际运行状态和每个节点的阶段记录。基线排序清单的 SHA-256 为 `4ed4569748e7619f32419fb34f8ba249f11a11a3831684f7371aed4bffe4de30`。[基线清单](baseline-node-ids.txt) · [优化后清单](optimized-node-ids.txt) · [逐个节点及结果](node-parity.tsv) · [新增自检清单](added-node-ids.txt) · [基线 skip](baseline-skip.tsv) · [优化后 skip](optimized-skip.tsv)

两次均在仓库根目录执行收集与全量测试。`-vv` 抵消 Makefile 默认的 `-q` 并记录每个节点的结果，`/usr/bin/time -p` 包住整个 `make test`。最后一个命令根据两轮日志生成逐例对照和分域统计。[基线收集](baseline-collection.log) · [基线全量](baseline-test.log) · [优化后收集](optimized-collection.log) · [优化后全量](optimized-test.log) · [复算输出](parity.log)

```sh
make test PYTEST_ARGS=--collect-only
PYTEST_ADDOPTS=-vv /usr/bin/time -p make test PYTEST_ARGS='--durations=0 --durations-min=0 -rs'
python3 artifacts/acceptance/10a/compare.py
```

## 按测试域累计耗时

单位为秒，箭头左、右分别为基线和优化后。按测试目录归组，根目录下的测试按文件归组。每格累加 pytest 原始日志中保留两位小数的耗时。收集、插件启动等成本以及逐项取整会使合计与外层墙钟有差异。[可复算脚本](compare.py)

| 测试域 | setup 前 → 后 | call 前 → 后 | teardown 前 → 后 | 合计前 → 后 | 节省（秒） |
| --- | ---: | ---: | ---: | ---: | ---: |
| `arch` | 0.01 → 0.01 | 0.00 → 0.00 | 0.00 → 0.00 | 0.01 → 0.01 | +0.00 |
| `collector` | 3.90 → 1.68 | 4.22 → 3.81 | 0.31 → 0.32 | 8.43 → 5.81 | +2.62 |
| `contracts` | 3.27 → 3.37 | 24.49 → 24.63 | 0.72 → 0.44 | 28.48 → 28.44 | +0.04 |
| `db` | 0.40 → 0.38 | 0.21 → 0.21 | 0.00 → 0.00 | 0.61 → 0.59 | +0.02 |
| `demo_seed` | 0.88 → 0.42 | 178.85 → 169.03 | 12.32 → 1.90 | 192.05 → 171.35 | +20.70 |
| `evaluation` | 8.27 → 4.82 | 103.62 → 46.99 | 7.05 → 1.29 | 118.94 → 53.10 | +65.84 |
| `fixtures` | 0.06 → 0.05 | 0.29 → 0.29 | 0.00 → 0.00 | 0.35 → 0.34 | +0.01 |
| `integration` | 0.91 → 0.76 | 5.43 → 5.67 | 0.03 → 0.04 | 6.37 → 6.47 | -0.10 |
| `kb` | 30.59 → 8.39 | 119.58 → 64.32 | 6.84 → 1.02 | 157.01 → 73.73 | +83.28 |
| `kernel` | 0.00 → 0.00 | 0.10 → 0.10 | 0.00 → 0.00 | 0.10 → 0.10 | +0.00 |
| `runtime` | 0.00 → 0.05 | 0.00 → 3.34 | 0.00 → 0.01 | 0.00 → 3.40 | -3.40 |
| `settings` | 0.00 → 0.00 | 0.01 → 0.01 | 0.00 → 0.00 | 0.01 → 0.01 | +0.00 |
| `workbench` | 7.91 → 3.83 | 168.95 → 54.96 | 10.51 → 1.51 | 187.37 → 60.30 | +127.07 |
| `worker_logging` | 0.00 → 0.00 | 6.77 → 6.66 | 0.00 → 0.00 | 6.77 → 6.66 | +0.11 |
| **合计** | 56.20 → 23.76 | 612.52 → 380.02 | 37.78 → 6.53 | 706.50 → 410.31 | +296.19 |

## 剩余耗时与三个专项测点

三个全历史用例的调用阶段合计 **154.91 秒**（基线 144.71 秒），占优化后外层墙钟的 37.5%。下表列出优化后调用时间最长的 8 个节点。

| 用例 | 基线 call（秒） | 优化后 call（秒） |
| --- | ---: | ---: |
| `test_demo_seed.py::test_sync_after_seed_uses_ba_even_at_identical_timestamp` | 53.38 | 63.57 |
| `test_demo_seed.py::test_seed_after_ba_reconciles_adoption_and_preserves_task_fields` | 43.96 | 46.55 |
| `test_demo_seed.py::test_repeat_seed_and_reset_touch_only_managed_main` | 47.37 | 44.79 |
| `workbench/test_rework_seed.py::test_reset_removes_demo_analysis_and_restores_only_seed_catalog_memberships[True]` | 69.54 | 17.91 |
| `workbench/test_rework_seed.py::test_reset_removes_demo_analysis_and_restores_only_seed_catalog_memberships[False]` | 55.61 | 17.11 |
| `workbench/test_rework_seed.py::test_demo_only_reset_restores_initial_counts_after_analysis_advances_past_fixture_weeks` | 37.24 | 11.47 |
| `kb/test_seed_baseline.py::test_make_seed_preserves_confirmed_pins_and_active_release_until_reset` | 50.36 | 11.31 |
| `evaluation/test_rework_cost_wiki_seed.py::test_demo_reset_restores_only_the_demo_gate_review` | 52.19 | 8.91 |

600 任务专项仍真实生成 600 个任务，运行两次周分析，验证相同抽检队列、人工评分和低置信度分层。另行对 9 个相关用例计时，分别包住夹具显式调用的 `Session.flush()`、6 个 `make kb-ci` 子进程和离线 ONNX 会话构造（含校验失败路径）。这组定点运行独立于上面的全量墙钟。[计时插件](profile_hotspots.py) · [基线定点日志](baseline-hotspots.log) · [优化后定点日志](optimized-hotspots.log)

| 专项 | 全量中的 call 前 → 后（秒） | 独立测点调用数 前 → 后 | 独立测点累计前 → 后（秒） |
| --- | ---: | ---: | ---: |
| 600 个任务与两次抽检 | 1.30 → 2.83 | 1,202 → 1,202 | 0.5870 → 0.6188 |
| 真实 KB Git CI | 5.44 → 4.42 | 6 → 6 | 3.4526 → 3.5968 |
| 离线 ONNX | 0.89 → 0.93 | 7 → 7 | 0.0650 → 0.0670 |

1,202 次显式 flush 包含第二次周分析前新插入的 1 个任务。基线中这些调用共 0.5870 秒，因此本工单保留现有 600 任务构造方式。

```sh
PYTHONPATH="$PWD/artifacts/acceptance/10a" make test \
  PYTEST_ARGS='-p profile_hotspots tests/workbench/test_weekly.py::test_sampling_600_cap_strata_and_rerun_preserves_grades tests/kb/test_admission.py::test_07_kb_ci_rejects_bare_gitlab_token_in_markdown_body tests/kb/test_admission.py::test_07_kb_ci_allows_gitlab_prefix_and_placeholders_at_clean_pin tests/kb/test_offline_models.py'
```

## 种子输入与保留的验证

| 用例 | 实际输入及覆盖 |
| --- | --- |
| 完整 seed、重复 seed、重置 | 首次从真实 `make seed` 进入，使用独立数据库、桶和 Git 目录。三次分别查库，核对 **363 个任务、409 轮、363 条 MR、363 张归因卡、49 个 KB 成员、8 个模式**。W44–W48 任务依次为 **48、62、77、80、96**，每周恰好抽检 20 张。另查 `ds-v1.0` 冻结清单中的 96 个唯一 ID 和 `demo-gate-09` 的 `PENDING_REVIEW`。原有 CLI 配置检查和通用抽检的 15–20 范围仍有各自用例。 |
| 完整同步与修复 | 首次 seed 和重置后均同步 365 条。先运行 BA 再 seed 的用例逐一核对 360 个历史 MR ID、14 个规则命中 ID、保留的本地字段和修复幂等性。这两条用例与上一条合计执行 **10 次全历史 seed**。 |
| 部分历史修复 | 两周各 13 条历史。用真实回放验证 1 条非命中的 `ACCEPTED_CLICK`，相似度恰为 `1.0`，并覆盖两条规则命中记录。连续两次 seed 均校验归档字段。 |
| 工作台重置 | W47、W48 各 16 条历史。真实周分析从 8 个初始模式得到 **4 个派生模式**。三条用例覆盖非零初始频次、非 demo 成员保留、孤儿清理、连续两次重置、推进至 W52 再恢复。曾试过四周各 8 条，同样有 32 条历史，但初始频次全零，原断言捕获了差异。[试验日志](subset-trial.log) · [选定子集实跑](seed-subsets.log) |
| 无历史用例 | KB 基线修订、HTTP 工具与 `make kb-benchmark`、评测池、门禁重置和原有 MR 状态流转用例均使用独立可写副本，移除副本里的 `collector_history.json`。Git 目录与输入目录互为同级。评测 HTTP 客户端在配置输入后才建应用。保留真实 HTTP、192 次执行及其他批次审核结果校验。[HTTP、基准及评测日志](seed-subsets.log) |

31 次正常 seed / reset 调用由原来的 **30 次全历史、1 次无历史** 调整为 **10 次全历史、11 次多周子集、10 次无历史**。每个精简用例在首次读取前配置独有路径，同一路径上的重复 seed 复用同一份历史输入。`tests/evaluation/test_finding_review.py` 继续使用原始记录。

## 隔离与清理

- **PostgreSQL** 每个用到迁移模板的 pytest 进程创建一个 `bwd_tpl_<uuid>`。事务提交、连接归还和 `engine.dispose()` 完成后，关闭模板的新连接，只向测试暴露模板名。自检核对零会话、克隆库身份、Alembic head、23 张 public 表和 4 张 legacy_eval 表、全部业务表为空，并检查 `vector`、`pg_trgm`。向一个副本提交的写入在下一个副本中不可见。共享可写的 `migrated` 使用独立数据库，默认 `db_factory()` 从 `template0` 建空库。
- **Git** 根 conftest 只构建一次三组工作树与 bare 仓，使用仓库已有的 Git 配置和钩子隔离逻辑。每例独立复制文件、权限和 heads，并重新绑定 `LocalBareGit`。自检比对全部副本文件内容、权限与 inode，再修改 A 的内容和权限并推送，核对 B 和模板的 refs、内容及权限。三个仓均检查 remote、alternates、gitdir 和软链接。
- **MinIO** 两套夹具共用同一清理函数，在创建桶前校验回环主机。递归枚举 `DeleteObject`，由 SDK 按最多 1,000 个对象一批删除。测试覆盖空桶、1,003 个对象按 1,000 + 3 拆批、收齐多项失败的桶名/键/错误码，以及保留列表或请求的原始异常。对象清空成功后才删除桶。
- **失败、中断与并发** 迁移中先建表再触发数据库异常，核对刚刚登记的模板已删除。两个真实 pytest 子进程各持有 1 个模板、1 个副本和 2 个桶。向一个发送 SIGINT 后逐名确认其资源消失，另一个进程仍可连接自己的数据库并读取两个桶中的对象，正常退出后其登记项也全部消失。两个子进程共用的模拟工作库保有原表和哨兵行。每次会话结束都只复查本进程登记的精确名称。[失败起点](self-checks-red.log) · [自检与两份资源登记](self-checks.log)

## 门禁与复核

| 命令 | 结果 |
| --- | --- |
| `make arch-check` | 7/7 导入契约、7/7 架构测试、Ruff、mypy 152 个文件、ESLint 全部通过。[日志](arch-check.log) |
| `make db-migrate` | `bwd_migrate_test` 完成 upgrade head → downgrade base → upgrade head，两个 schema 的表数依次为 23/4 → 0/0 → 23/4。[日志](db-migrate.log) |
| `make test PYTEST_ARGS='-svv tests/runtime'` | 10 个资源自检通过。双进程探针由并发用例启动。[日志](self-checks.log) |
| 精简种子专项 | 7 个用例通过，包含 3 个工作台重置用例和 4 个 KB / 评测种子用例。完整命令在日志首行。[日志](seed-subsets.log) |
| 完整 seed 与部分历史修复 | 2 个用例通过，首次真实 `make seed` 的输出和完整命令在日志中。[日志](fixture-checks.log) |

变更集中于测试资源、相关 seed 用例、10a 工单状态和本验收目录。依赖和锁文件、业务源码、迁移、契约、种子脚本及仓库原始夹具均以 `ee7f685` 为核对基准。[改动文件清单](files.txt) · [范围检查](guardrails.log)

中间返工可用 `make test PYTEST_ARGS='tests/<受影响域>'` 定位问题，签收前运行全量 `make test`。建 `/tmp` 复核副本时可排除 `.mypy_cache`、`.ruff_cache`、`.pytest_cache` 和 `web/dist`。保留全部未跟踪交付文件以及可用的 Git 索引，使 `git ls-files --stage fixtures` 仍能检查夹具。

## 收口微调（响应 Codex 独立复验的 2 项资源清理意见）

针对 `backend/tests/runtime_resources.py` 补齐两项微调（其余业务源码、夹具与 773 个基线用例零改动）：
1. **先登记进 `try/finally` 再创建资源**：`disposable_database()` 与 `local_bucket()` 均在调用 `CREATE DATABASE` / `make_bucket` 之前登记精确名称并进入 `try/finally`（回收配合 `DROP DATABASE IF EXISTS` 与 `bucket_exists`，且 PG 清理使用新的 `admin_connection`），防止创建刚完成、驱动返回前收到 `SIGINT` 时遗漏登记或回收。
2. **正常退出恢复连接泄漏报错**：正常退出路径使用普通 `DROP DATABASE IF EXISTS`（遇到未关闭客户端连接时抛出 `psycopg.errors.ObjectInUse`，与 `ee7f685` 基线一致，并在 re-raise 前用 `WITH (FORCE)` 避免残留孤立库）；仅在异常/中断路径（含 `KeyboardInterrupt`）直接使用 `WITH (FORCE)` 兜底回收。

增量验证（新增 3 项自检，共 13 项 `tests/runtime` 自检）：
- `make arch-check`：通过（7/7 导入契约、7/7 架构测试、Ruff、mypy 152 文件、ESLint 通过）。
- `cd backend && uv run --locked pytest -svv tests/runtime`：**13 passed in 9.69s**（含 `test_interrupt_after_create_database_registers_and_drops`、`test_normal_exit_raises_object_in_use_on_leaked_connection`、`test_interrupt_after_make_bucket_registers_and_removes`）。
- `cd backend && uv run --locked pytest -q -x tests/db tests/workbench/test_weekly.py tests/evaluation/test_finding_review.py`：**92 passed in 8.31s**（覆盖 `template0` 建库、模板克隆、FastAPI `TestClient` 多引擎连接池关闭、`demo_targets` 批删及 `DROP DATABASE IF EXISTS` 零泄漏）。
- `cd backend && uv run --locked pytest -q --collect-only`：**786 tests collected**（基线 773 节点未改动，新增自检由 10 条增至 13 条；本次增量未重跑 7 分钟全量 `make test`）。
