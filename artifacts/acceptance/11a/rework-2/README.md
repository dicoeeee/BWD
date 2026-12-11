# 11a 第 2 轮收口返工

基线为 `main@8dc3bcd`，本轮在第 1 轮的未提交工作区上修复两项 P1 和一项 P2。工单与总表均为 `in_review`，等待三方收口复验。[本轮改动清单](files.txt)

## 三项回归

| 问题 | 可复验结果 |
| --- | --- |
| 历史异常 ID 影响无关请求 | 注册仍拒绝保留字、斜杠和空白，Skill 与绑定两种 POST 均返回 422。读取保留库内原始 ID，并继续执行可见性过滤。加入历史 Skill `old/skill`、`resolve` 和绑定 `bindings`、`old binding` 后，列表、解析和预览均返回 200。Alpha 继续解析到默认 Skill，Beta 命中自己的历史绑定。采集成功提交游标，第二次同步处理 0 个任务。[列表](legacy-registry-list.json) · [解析](legacy-registry-resolve.json) · [预览](legacy-registry-preview.json) · [采集读回](legacy-registry-collector.json) |
| 摘除套件后，已冻结的标准批次无法重放 | 在评测服务已提交第一条试次后注入连接中断。摘除套件后原样重提返回 200，保留原基线臂 UUID，补齐候选臂，由 1 条变为 2 条。已完成批次原样重提也返回 200，两条 UUID 均相同。更改冻结参数、冒用其他 Skill 回执、HTTP 重提历史种子录制均返回 409。无套件新建标准批次返回 409，实际为 0 个清单、0 条试次。[中断重放](replay-partial.json) · [完成后重放](replay-completed.json) · [历史录制拒绝](historical-replay-denied.json) |
| 纯空白外验 ID 误报成功 | 无 MR 的版本流水线分别传入 `null`、空串和混合空白字符。清空 A 后，数据库中的外验 ID 与状态均为 `null`，`SINGLE_ROUND_CLEAN_PASS` 消失。随后单独上报成功状态也无法恢复标签，直到 B 携带有效回执。S2 单独回算存留空白 ID 的旧轮次也通过了成功、失败两组反例。[逐轮读回](whitespace-outer-receipt.json) |

新建标准批次在持有批次 ID 锁、确认尚无清单后检查真实 Git 目录。已有清单继续校验提交参数、数据集和 S8b 回执身份，使用冻结成员和原幂等键派发。

## 实跑结果

修复前同组 16 项回归为 **12 failed，4 passed**，四项通过用例验证了原有严格创建校验。修复后 **16 passed**。[红灯日志](red.log) · [绿灯日志](targeted.log)

| 命令 | 结果 |
| --- | --- |
| `make arch-check` | 7 项导入契约、7 项 grimp 测试通过。Ruff、mypy（174 个文件）及前端 ESLint 通过。[架构日志](arch-check.log) |
| `make db-migrate` | 专用库的 `public / legacy_eval` 表数完成 25/4 → 0/0 → 25/4 往返。[迁移日志](db-migrate.log) |
| `make openapi` | 两份生成物连续导出逐字节一致。创建请求与 6 处路径参数保留严格 ID 校验，历史读模型以字符串返回 ID。[导出与摘要](openapi.log) |
| `make web-verify` | TypeScript 类型检查与 Vite 生产构建通过。[Web 日志](web-verify.log) |
| `make test` | **994 passed，1 skipped**，耗时 884.73 秒。唯一跳过项为可选 live iCode 实机烟测。[最终全量逐例日志](test.log) |

兼容专项 **58 passed**，覆盖上一轮收口、冻结重放与并发、单连接约束、消费者隔离和 ANTI-02。独立 `legacy_eval` 契约 **19 passed**。一次全量预检出现失败后中断，定位的种子重置用例在最终工作区单独复测 **1 passed**，随后在完整套件中再次通过。[兼容专项](compatibility.log) · [单 Schema 契约](legacy-eval-isolation.log) · [预检记录](preliminary-test.log) · [种子重置复测](seed-reset.log)

冻结的 0001 SQL、KB 域和 Platform A 端口均已逐字节对照基线。16 个 KB OpenAPI 路径及其引用的 45 个 Schema 与基线一致。17 个本轮手写 Python 文件最长 280 行，整个 11a 的 102 个手写 Python、SQL 文件最长 347 行。[冻结边界](frozen-boundaries.log) · [逐文件行数](source-lines.log)
