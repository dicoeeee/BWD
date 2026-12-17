# 工单 16 第一次返工 · 并发操作复核

2026-12-16，基线 `main@6400fab` 加工单 16 首轮未提交改动。本次只修复独立评审提出的三个 P1 并复测快速演示。工单保持 `in_review`，等待三方复验。E1–E3 仍为 `pending`。未提交 Git，未接入企业服务。

[本轮改动](files.txt) · [工单 16 累计文件](ticket-files.txt) · [首轮记录](../README.md) · [并发浏览器测试](../../../../web/e2e/16-web-eval-release-concurrency.spec.ts)

## 独立评审反例与回归

| 问题 | 修复 | 复验结果 |
| --- | --- | --- |
| P1-1　拒绝后跳转到另一批次 | 在展示发布操作前把默认的 `batch_run_id` 写入当前 URL。刷新列表保留选中项，发布错误保留在原报告中。 | 另一操作者新增 P0 并提交新 PASS。原批次收到 409，选中项仍为 `demo-gate-11b`，显示缺失样本及资格原因，发布按钮禁用。显式选择新批次后恢复。 |
| P1-2　回滚沿用旧 KB 兼容确认 | UI 按快照保存勾选，随回滚提交 `expected_snapshot_id`。先校验回滚计划，再在发布锁内校验当前快照。 | K1 推进到 K2 后，原确认返回 409，在线状态不变。刷新后取消勾选，重新确认 K2 后仅回滚 Skill 并保留 K2。后端另验缺失快照、锁内变化与其他漂移的人工确认分支。 |
| P1-3　同 ID 新建覆盖已生效 P0 | 新建请求带 `create_only=true`，在样本锁内先校验权限再判重。 | 新建遇到同名 P0 返回 409，原记录及版本不变，草稿保留。换 ID 后成功创建 v1。两笔并发新建只有一笔可成功。 |
| P1-3　批量追加丢失标签 | 单纯追加用 `append_tags` 在锁内合并当前头版本。先保留现有标签顺序，再追加去重后的新值。 | 对方将 `smoke` 替换为 `other-reviewer`，追加后结果为 `other-reviewer, newtag`。并发追加均保留，重试相同内容不会增加版本。 |

额外覆盖两条编辑路径。单项编辑冲突会保留输入，关闭后能读到最新版本。批量同时修改难度与追加标签时，任一前置条件失效会拒绝该样本的全部修改，保留失败项，重新核对后可再次提交。其他样本保持独立处理。

### 契约和兼容性

- 样本状态变更可能不增加版本号。单项修改、批量替换和排除都带 `expected_sample_version` 与 `expected_status`。纯标签追加仅带观察到的状态，允许在最新内容上合并。前置条件不进入样本摘要或冻结版本。
- 为兼容现有策略迁移调用，原 POST 不指定 `create_only` 仍支持 upsert，未传前置条件的旧 PATCH 保持原语义。其他客户端需要采用[新版契约](../../../../contracts/api.md)才能获得相同并发保护。需保留已发生变化的 KB 时，仅传 `kb_compatible=true` 的回滚请求会被拒绝。
- 数据库、ORM、迁移与 `PlatformAPort` 无改动。新增请求字段同步到了 OpenAPI 和生成的 TypeScript 类型。

## 验收证据

| 命令 | 结果 |
| --- | --- |
| [先行后端测试](red.log) · [Git 调用次数](git-red.log) | 样本与回滚 5 项失败，Git 候选引用解析实测启动两次进程。修复后[专项 12 项](regression.log)通过。 |
| [make web-e2e 旧构建](web-red.log) · [默认报告旧构建复现](gate-before.log) | 旧构建未返回预期写入冲突，标签出现覆盖。首轮批次断言误用 option 的输入值，改成读取其 value 属性后单独复跑，原报告实际切换到了 `peer-pass-16`。 |
| [make test PYTEST_ARGS=…](targeted.log) | 60 项通过，包含并发、状态、Git、回滚、门禁、观察和 ANTI-01、ANTI-04。精确路径见日志首行。各轮专项与全量有交集，不相加。 |
| [make arch-check](arch-check.log) | 7 项依赖契约、7 项边界测试、Ruff、mypy 220 个文件、ESLint 通过。 |
| [make openapi](openapi.log) · [结构检查](schema-zero-diff.log) | 连续两次导出的 OpenAPI 与 TypeScript 各自的 SHA-256 一致。结构差异为零。 |
| [make web-verify](web-verify.log) | 类型检查、构建、Playwright 74 项通过。工单 16 共 18 项，含 6 项并发验收。全库 56 个正向页面原始错误为 0，16 个负向页面共 14 次 409、2 次 404，另有 2 项监听规则测试。应用及意外控制台错误、页面异常、5xx 和横向溢出均为 0，154 次控件边界检查通过。 |
| [make test](test.log) | 1376 项通过，1 项[预期跳过](skip.log)，耗时 1508.14 秒。未设置 `BWD_RUN_LIVE_ICODE_SMOKE=1`，未调用真实 iCode。 |
| [make demo 与 make demo-reset](demo-smoke.log) | 默认 Git 入口下连续三批均通过。人工补偿、同决策重放及初始发布状态恢复均通过。 |

`make web-verify` 为并发复核、原有工单 16 场景、其他页面分别初始化临时库与存储桶。并发操作由同一后端的另一笔真实请求触发。每个预期失败页面只允许一个预先声明的 404 或 409 及其对应的 Chromium 资源日志，保留全部原始计数并断言页面恢复。负向页面未用于正式截图。

## 默认 Git 入口的演示计时

沿用同一快速模式、选样与断言。每批从点击提交到收到完成响应，核对独立批次 ID、完成时间、PASS、31 对和 62 次执行。首次验收时默认入口的[两次计时](../demo-timings.log)为 3238 和 3170 毫秒。此次将裸仓检查和候选引用解析合并为一次 `git rev-parse`，每次仍检查仓库与最新标签指向，未缓存可变引用。

| 本地同一演示服务 | 第一次 | 第二次 | 第三次 |
| --- | ---: | ---: | ---: |
| 默认 `/usr/bin/git`，Apple Git 2.50.1 | 2457 ms | 2050 ms | 2239 ms |

这是本机单独演示时的三次观测，不能推断其他机器或高负载下的时延。演示未修改 PATH 中的 Git 选择。工单明确要求的后端全量串行 `make test` 单独使用 Xcode 内同版本的 Git，取消设置 `PYTEST_ARGS`、`PYTEST_ADDOPTS`、`PYTEST_PLUGINS` 和 `PYTHONWARNINGS`。

从仓库根目录复现演示，需本地 Docker 服务及空闲的 Redis 逻辑库 15。复用[演示脚本](../demo-smoke.py)，临时数据库与桶已自动清理。

```bash
cd backend
PYTHONPATH=tests UV_CACHE_DIR="$PWD/../.local_runtime/uv-cache" uv run --locked python -u ../artifacts/acceptance/16-web-eval-release/demo-smoke.py
```

计时后通过顶栏选择 `timeout_and_query_fails`，以种子批次 `demo-gate-11b` 发起发布。核实仍为原在线版本后执行人工补偿。重置后核对 5 条已生效发布、全部在线版本与摘要、KB、锁及资格。末尾 `Error 130` 来自脚本主动中断本次演示的前台管理进程，清理校验通过，脚本退出码为 0。

## 正式截图

[浅色报告](01-main-light.png) · [深色报告](02-main-dark.png) · [容量预估](03-interactive-tag-picker-capacity.png) · [人工确认与历史趋势](04-interactive-pending-manual-confirm.png) · [空筛选](05-empty-state.png) · [嵌入模式](06-embed-mode.png)
