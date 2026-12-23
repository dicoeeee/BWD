# 06　后台操作与接口

[使用指南](README.md)　/　数据采集、知识快照、Agent 工具、评测运行、排障

本章给平台维护者和集成开发者。日常审核、评测与发布优先使用前五章的页面。示例仅用于本机 mock，应用由 `make demo` 启动。请求头 `X-BWD-User` 只在模拟身份模式使用。接口结构以 [OpenAPI](../../contracts/api/openapi.json) 为准，字段约束和并发语义见 [接口契约](../../contracts/api.md)。

## 1. 先做只读检查

在同一终端设置下面两个变量。若改过 API 端口，请替换 8000。根路径的健康检查不带业务前缀。服务关闭了交互式文档页，可直接读取 [本地 OpenAPI](http://127.0.0.1:8000/openapi.json)。

```sh
base=http://127.0.0.1:8000
api="$base/api/v1"
curl -fsS "$base/healthz"
curl -fsS "$base/readyz"
curl -fsS -H 'X-BWD-User: reviewer' "$api/releases/active"
curl -fsS -H 'X-BWD-User: reviewer' "$api/audit/tasks/demo-alpha"
curl -fsS -H 'X-BWD-User: reviewer' "$api/releases/eligibility?batch_run_id=demo-gate-11b"
```

healthz 正常只代表进程能响应。readyz 还会返回数据库、Redis、对象存储、适配器模式和模拟开关。发布资格接口的 `eligible` 与 `reasons` 可用来解释按钮为何禁用。

## 2. 补采数据或重算一周

| 后台活动 | 默认节奏 | 怎么确认 |
| --- | --- | --- |
| BA 任务采集 | 每 5 分钟 | 任务、轮次、尝试、分类入库，整页提交后才推进游标。按任务 ID 查审计页 |
| MR 生命周期与人工净 Diff 回补 | 每 24 小时 | 各仓库分别回补。回到原任务核对 MR 状态、提交范围、人工变更和采纳信息 |
| 周分析与建议生成 | 每周一 02:00 UTC | 对活跃 Skill 分别处理上一个完整 UTC 周。核对分组模式、归因抽检和建议队列 |
| Wiki 导入扫描 | 每 10 秒 | 观察迁移批次由导入中转入抽检，批准后检查 Git 回执 |
| 评测维护 | 每 60 秒刷新待决，每 5 分钟扫描归档 | 对照批次和运行状态，核查报告对应的冻结版本 |

下列请求会写入或更新数据，按需要单独执行。两个采集请求只接受空请求或空对象，返回 202 表示已入队。确认 Worker 消费后再检查结果。周重算可能生成建议，应先确认目标周与 Skill。

```sh
curl -fsS -X POST -H 'X-BWD-User: reviewer' "$api/collector/sync/ba"
curl -fsS -X POST -H 'X-BWD-User: reviewer' "$api/collector/sync/mr-backfill"
curl -fsS -H 'X-BWD-User: reviewer' -H 'Content-Type: application/json' \
  -d '{"skill_id":"ci-self-healing","week_key":"2026-W48"}' "$api/workbench/pipeline/run"
```

## 3. 从一份 Git 回执构建候选知识快照

先用 reviewer 读快照列表。选定要沿用的基线，取出各仓库 `repo_commits` 下的 `commit_sha`。将实际变更仓替换为 [候选编辑或 Wiki 写入](02-knowledge.md) 的目标提交，保留其他仓的 SHA。请使用完整提交 SHA，文件的 blob_sha 仅用于内容核对。

```sh
curl -fsS -H 'X-BWD-User: reviewer' "$api/kb/snapshots"
```

以下示例要求先把三个变量设置成上一步核对的提交。默认演示包含 shared、alpha、beta 三个知识仓。静态检查会核对元数据、范围、词表和关系，漏传的仓在 `make kb-ci` 会使用其 main，因此建议显式提供完整组合。

```sh
make kb-ci KB_COMMITS="bwd-kb-shared=${shared_sha:?} bwd-kb-alpha=${alpha_sha:?} bwd-kb-beta=${beta_sha:?}"
```

检查通过后再发构建请求。只有具备所有成员仓访问权限的审核人可构建。

```sh
curl -fsS -H 'X-BWD-User: reviewer' -H 'Content-Type: application/json' \
  "$api/kb/snapshots/build" --data-binary @- <<JSON
{"repo_commits":{"bwd-kb-shared":"${shared_sha:?}","bwd-kb-alpha":"${alpha_sha:?}","bwd-kb-beta":"${beta_sha:?}"}}
JSON
```

记录返回的 `snapshot_id`、`build_status` 和仓库组合。相同提交和索引版本可能复用快照。只有 ready 才可供选择，线上状态另看 `is_active_release`。在知识库切换到候选，逐条核对正文、反例、关联和产品预览。Wiki 冷启动、紧急停用须满足各自的文件差异限制，见 [发布章节](05-release.md)。

## 4. 给 Agent 提供知识

日常 Web 检索使用人用接口。Agent 走下面六个 HTTP 工具，独立 CLI 和 MCP 客户端在一期仓库之外。先明确产品和项目，针对同一次运行、同一个失败对象，始终传相同的 `run_id` 和 `failure_object_key`。BWD 工具读取同一快照，后续请求带回首次返回的快照 ID。

```sh
curl -fsS -H 'X-BWD-User: alpha' -H 'Content-Type: application/json' \
  -d '{"run_id":"guide-run-01","failure_object_key":"compiler-1","product":"alpha","project":"core","query":"Java 编译目标","hops":1}' \
  "$api/kb/tools/search"
```

从结果中选择适用条目，用完整 node_ref 读取正文。下面的变量分别填返回的快照和节点，不要截断其中的冒号。若在同一运行中继续查阅，请在预算时间内完成。

```sh
curl -fsS -H 'X-BWD-User: alpha' -H 'Content-Type: application/json' \
  "$api/kb/tools/read" --data-binary @- <<JSON
{"run_id":"guide-run-01","failure_object_key":"compiler-1","product":"alpha","project":"core","snapshot_id":"${snapshot_id:?}","node_ref":"${node_ref:?}"}
JSON
```

| 工具 | 用途和下一步 |
| --- | --- |
| ls | 浏览一层目录、标题和摘要，按需缩小范围 |
| grep | 用 pattern 查匹配行及上下文。分页也计检索，返回大量正文可能同时计阅读 |
| search | 语义与文本检索，可限定分类、技术实体、节点类型和跳数，返回候选条目 |
| read | 传 node_ref 阅读过滤后的 BWD 正文和关联，或传 wiki_page_id 读取 Wiki 修订，二选一 |
| graph | 传 node_ref 和 hops，按需指定关系类型，查看 1 或 2 跳邻居 |
| wiki_search | 在授权产品中按 query 回查 Wiki。Wiki 回查可以在没有线上 BWD 快照时使用 |

每个失败对象在 BWD 与 Wiki 之间共享最多 **3 次检索、3 次全文读取、60 秒**。ls 和 graph 记为浏览。超时或预算用尽应停止检索并保留原因。BWD 工具按快照、允许仓库、可信访问范围、AI 可读标志和可用状态过滤，关系声明文件也要可见。请记录实际案例来源、版本、快照及引用，不要把浏览目录当作已采用案例。

## 5. 评测服务和模拟控制

- **单次运行**　通常由批次派发。维护旧调用时可向运行入口提交 `{"legacy_eval_id":"已有样本ID"}`，兼容 eval_id 别名。返回 run_uuid 和幂等键。用 UUID 查询当前状态。运行状态允许取消时，由审核人提交取消请求，随后重新查询状态。
- **批次重试**　从冻结清单读取批次、样本版本、基线或候选、重复序号、产品、快照、包摘要和下载配置。相同幂等键和相同请求返回原 UUID，同键不同请求会冲突。新尝试须递增 attempt_seq 并引用 retry_of_uuid。结果未知时优先查原记录，避免把网络重试变成新的评测。
- **发现项**　按批次、来源和状态查询。评测运行与线上任务来源要分开看，线上任务受产品与项目权限约束。确认违规或有依据地豁免会记录审核人，终态不重复处置。
- **模拟控制**　仅在 mock 启用。先读当前状态，记录后按需修改。下例只开快速评测，演示结束按原值恢复。平台模式另见 [异常演练](05-release.md)。

```sh
curl -fsS -H 'X-BWD-User: reviewer' "$api/dev/mock-faults"
curl -fsS -H 'X-BWD-User: reviewer' -H 'Content-Type: application/json' \
  -d '{"eval_fast_demo_mode":true}' "$api/dev/mock-faults"
```

## 6. 故障定位

| 现象 | 先检查 | 然后处理 |
| --- | --- | --- |
| 启动失败或 readyz 返回 503 | Docker、端口占用、pg / redis / storage 哪项为 false | `make up`，必要时 `make db-upgrade` 后再启动。迁移往返 `make db-migrate` 只针对专用临时库 |
| 页面有数据但后台不推进 | Worker 是否运行、Redis 连接、批次和任务 ID | 已运行 demo 时不要另开重复调度器。分开启动可用 `make api-dev`、`make worker-dev`、`make web-dev` |
| 403 或看不见条目 | 身份、产品、项目、仓库、操作是否限审核人 | 回到授权范围。共享条目写入和 Wiki 审批由审核人操作 |
| 404 | ID、所属 Skill、固定快照、输入包和原始文件是否存在 | 清除筛选并刷新。补齐缺少的输入包后只重试失败项 |
| 409 | 读返回的 code、message、detail | 先刷新基线。评测计划变化须重新核对，确认或发布冲突先读当前结果 |
| 422 | 必填字段、参数类型、JSON 对象、版本或引用格式 | 对照接口契约修正后再提交 |
| 408 或 429 | 检索期限和共享预算 | 停止当前对象的检索，记录已取得的证据与缺口 |
| 5xx 或网络中断 | 记录时间、request_id、对象 ID 和调用阶段 | 对写操作先核实是否落库。批次用原批次重试，发布用原记录恢复 |

日常开发可用 `make test-affected`，完整检查见 [持续集成](../../README.md)。知识检索基准入口为 `make kb-benchmark`。离线模型、适配器和路径由 [.env.example](../../.env.example) 定义，默认测试桩数据不能用于判断真实企业检索精度。

## 7. 完整接口速查

表中是完整 HTTP 路径。花括号替换成实际 ID。每个写操作先阅读对应章节的前置条件，特别是冻结版本、写入基线和审批资格。

| 请求 | 用途 |
| --- | --- |
| `GET /api/v1/audit/tasks` | 分页查询可见任务 |
| `GET /api/v1/audit/tasks/{healing_task_id}` | 获取任务、报告或人工 Diff 预览 |
| `POST /api/v1/collector/sync/ba` | 触发全局 BA 增量采集 |
| `POST /api/v1/collector/sync/mr-backfill` | 触发 MR 生命周期与人工变更回补 |
| `GET /api/v1/dev/mock-faults` | 读取模拟开关 |
| `POST /api/v1/dev/mock-faults` | 更新模拟模式或快速评测 |
| `GET /api/v1/eval/batches` | 查看批次列表 |
| `POST /api/v1/eval/batches` | 冻结计划并派发配对评测 |
| `GET /api/v1/eval/batches/{batch_run_id}` | 查看冻结清单、运行明细和门禁报告 |
| `POST /api/v1/eval/batches/{batch_run_id}/retry` | 对已完成但证据不足的批次，用同一候选重新评测 |
| `POST /api/v1/eval/batches/{batch_run_id}/return` | 选择失败样本及相关提案，记录原因并退回修改 |
| `GET /api/v1/eval/batches/{batch_run_id}/rework` | 核对候选的失败样本、关联提案、退回记录和重评批次 |
| `GET /api/v1/eval/datasets` | 列出已冻结的评测集版本 |
| `POST /api/v1/eval/datasets/freeze` | 生成不可变评测集版本 |
| `GET /api/v1/eval/findings` | 查询疑似假修复发现 |
| `POST /api/v1/eval/findings/{finding_id}/review` | 确认违规或记录误报豁免依据 |
| `POST /api/v1/eval/runs` | 创建单次评测或按幂等键重放 |
| `GET /api/v1/eval/runs/{run_uuid}` | 查看单次运行和证据 |
| `POST /api/v1/eval/runs/{run_uuid}/cancel` | 审核人取消运行 |
| `GET /api/v1/eval/samples` | 查询样本与生效状态 |
| `POST /api/v1/eval/samples` | 创建样本，新增时建议带 create_only=true |
| `GET /api/v1/eval/samples/heatmap` | 获取全库覆盖热力图 |
| `POST /api/v1/eval/samples/query` | 按规则预览选样和容量 |
| `PATCH /api/v1/eval/samples/{sample_id}` | 更新样本、追加标签或排除 |
| `POST /api/v1/eval/samples/{sample_id}/verify-repro` | 校验指定版本能否复现 |
| `POST /api/v1/kb/graph` | 按所选快照查看人用关系图谱 |
| `GET /api/v1/kb/items/{repo_id}/{node_id}` | 获取条目原文、摘要和授权预览 |
| `PUT /api/v1/kb/items/{repo_id}/{node_id}` | 按 blob 基线提交候选编辑 |
| `GET /api/v1/kb/items/{repo_id}/{node_id}/diff` | 对比两个完整提交 |
| `POST /api/v1/kb/items/{repo_id}/{node_id}/promote` | 创建脱敏晋升 PR |
| `POST /api/v1/kb/search` | 人用知识检索 |
| `GET /api/v1/kb/snapshots` | 列出可见快照和仓库提交 |
| `POST /api/v1/kb/snapshots/build` | 用固定提交构建复合快照 |
| `POST /api/v1/kb/tools/graph` | Agent 邻接查询 |
| `POST /api/v1/kb/tools/grep` | Agent 模式匹配 |
| `POST /api/v1/kb/tools/ls` | Agent 目录浏览 |
| `POST /api/v1/kb/tools/read` | Agent 读取 BWD 或 Wiki |
| `POST /api/v1/kb/tools/search` | Agent 组合检索 |
| `POST /api/v1/kb/tools/wiki_search` | Agent 查询授权 Wiki |
| `GET /api/v1/kb/wiki-migrations` | 按产品查看迁移条目 |
| `POST /api/v1/kb/wiki-migrations/batches` | 创建 Wiki 导入批次 |
| `GET /api/v1/kb/wiki-migrations/batches/{batch_id}` | 查抽检进度和批次状态 |
| `GET /api/v1/kb/wiki-migrations/{migration_id}` | 读冻结原文、目标文件与拟合入差异 |
| `POST /api/v1/kb/wiki-migrations/{migration_id}/decision` | 批准、退审或补写 Git |
| `GET /api/v1/releases` | 获取发布历史 |
| `POST /api/v1/releases` | 提交标准发布、Wiki 冷启动或紧急停用 |
| `GET /api/v1/releases/active` | 核对当前在线版本和 KB |
| `GET /api/v1/releases/eligibility` | 按批次读取发布资格与原因 |
| `GET /api/v1/releases/{release_id}` | 查看单次发布和审计记录 |
| `GET /api/v1/releases/{release_id}/live-observation` | 读取线上观察窗口 |
| `POST /api/v1/releases/{release_id}/manual-confirm` | 处理待人工确认操作 |
| `POST /api/v1/releases/{release_id}/resume` | 恢复中断的操作 |
| `POST /api/v1/releases/{release_id}/rollback` | 基于指定发布生成回滚记录 |
| `GET /api/v1/skills` | 列出可见 Skill |
| `POST /api/v1/skills` | 注册 Skill |
| `GET /api/v1/skills/resolve` | 按入口和范围查命中绑定 |
| `GET /api/v1/skills/{skill_id}` | 查看 Skill 详情及当前身份能力 |
| `PATCH /api/v1/skills/{skill_id}` | 修改配置、归档或恢复 |
| `GET /api/v1/skills/{skill_id}/bindings` | 查看依赖绑定 |
| `POST /api/v1/skills/{skill_id}/bindings` | 新增绑定 |
| `PATCH /api/v1/skills/{skill_id}/bindings/{binding_id}` | 按更新时间变更绑定 |
| `GET /api/v1/workbench/audit-sample` | 查询抽检队列及准确率 |
| `POST /api/v1/workbench/audit-sample/{card_id}` | 按分析摘要提交抽检结论 |
| `GET /api/v1/workbench/configs` | 读取当前生效配置文件 |
| `GET /api/v1/workbench/discussions/{subject_kind}/{subject_id}` | 查看问题或提案的研判对话、可引用的证据和最近决定 |
| `POST /api/v1/workbench/discussions/{subject_kind}/{subject_id}/decisions` | 记录待补证、暂不修改、外部跟踪或重新研判的决定 |
| `POST /api/v1/workbench/discussions/{subject_kind}/{subject_id}/turns` | 向 Agent 提问、补充约束或请求起草改动 |
| `POST /api/v1/workbench/discussions/{subject_kind}/{subject_id}/turns/{turn_id}/retry` | 重试指定的中断轮次 |
| `GET /api/v1/workbench/drafts/{turn_id}` | 对照正式方案预览该轮草案的文件差异、依据和约束 |
| `POST /api/v1/workbench/drafts/{turn_id}/apply` | 将选中草案带入正式评审并运行单项预检 |
| `GET /api/v1/workbench/improvements` | 按 Skill 与统计周查看改进事项、证据计数和研判决定 |
| `GET /api/v1/workbench/overview/weekly` | 查询周报和可见周次 |
| `GET /api/v1/workbench/patterns` | 查询问题模式和四周趋势 |
| `POST /api/v1/workbench/patterns/merge` | 执行同 Skill 软合并 |
| `PATCH /api/v1/workbench/patterns/{pattern_id}` | 忽略或恢复模式 |
| `GET /api/v1/workbench/patterns/{pattern_id}/evidence` | 查看命中任务、运行轮次及支持、反驳和待查数量 |
| `GET /api/v1/workbench/patterns/{pattern_id}/evidence/history` | 按统计周回看已存档的证据判定及引用轮次 |
| `POST /api/v1/workbench/patterns/{pattern_id}/evidence/{card_id}` | 对指定证据版本和任务轮次提交人工判定 |
| `POST /api/v1/workbench/pipeline/run` | 指定 Skill 和 UTC 周次运行分析 |
| `GET /api/v1/workbench/proposals` | 查询建议及冻结证据 |
| `POST /api/v1/workbench/proposals` | 创建建议并执行 S8a |
| `GET /api/v1/workbench/proposals/{proposal_id}/drafts` | 列出该提案可供审核的已完成草案 |
| `POST /api/v1/workbench/proposals/{proposal_id}/review` | 采纳、驳回或编辑重跑预检 |
| `GET /api/v1/workbench/proposals/{proposal_id}/revisions` | 回看正式修订的差异、预检回执和草案来源 |
| `GET /api/v1/workbench/s8b/receipts` | 读取 S8b 候选回执 |
| `POST /api/v1/workbench/s8b/verify` | 执行同 Skill 合并验证 |
| `GET /healthz` | 读取存活状态 |
| `GET /readyz` | 读取依赖就绪状态 |

[← 发布与回滚](05-release.md)　·　[返回指南目录](README.md)
