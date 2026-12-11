# 工单 11a 验收记录

工单状态为 `in_review`，等待三方验收。基线为 `main@8dc3bcd`。本包覆盖 Skill 注册与绑定、采集时固化归属、分层选样、标准批次门禁和默认 Skill 工作台的消费者隔离。

## 实跑结果

| 命令 | 结果 | 记录 |
| --- | --- | --- |
| `make arch-check` | 7 项 import-linter 契约、7 项 grimp 测试通过。Ruff、mypy（174 个文件）和前端 ESLint 通过 | [架构](arch-check.log) |
| `make db-migrate` | 专用库往返为 25/4 → 0/0 → 25/4。空库迁移、规范 SQL、ORM 的目录一致，共 442 列、124 项约束、73 项索引，跨 Schema 外键为 0，向量为 512 维 | [迁移](db-migrate.log) |
| `make openapi` | 导出 8 个注册与绑定操作，生成 TypeScript 类型。连续两次导出的两份文件均逐字节一致 | [OpenAPI](openapi.log) |
| `make web-verify` | TypeScript 检查与 Vite 生产构建通过 | [Web](web-verify.log) |
| `make test` | 964 passed，1 skipped，耗时 773.94 秒。跳过项为可选 live iCode 实机烟测 | [全量测试](test.log) |
| 专项 `make test PYTEST_ARGS=…` | 63 passed，覆盖 11a 专项、数据库目录对照、EvalService 契约和 ANTI-01/02/03 | [命令与逐例结果](targeted.log) |
| 独立 EvalService 契约 | 19 passed。测试库只有四张 `legacy_eval` 表，`public` 业务表为 0。空围栏、缺失 actor、等待锁期间属主变更或升为 P0 均有断言 | [隔离测试](legacy-eval-isolation.log) |

先行红灯包含 13 项失败和 2 项旧表数断言错误。补充的 5 个门禁反例覆盖宿主通过数和策略完整性。改绑后的回读反例验证了绑定引用能否还原当时的绑定内容。[基线红灯](red.log) · [门禁红灯](red-gate.log) · [绑定快照红灯](red-binding-snapshot.log)

## 业务证据

| 场景 | 观察结果 | 快照 |
| --- | --- | --- |
| 绑定可见性 | Alpha 用户只读到已授权项目的绑定。请求相同产品、项目和入口可解析到该绑定 | [Skill 与绑定](skills-bindings.json) |
| 同一冻结集的两份计划 | 默认 Skill 选出 2 个样本，版本流水线 Skill 选出 4 个。默认 Skill 持真实 S8b 回执提交成功，冻结清单排除了 Beta 的 P0 | [两份预览与标准提交](two-skills-same-dataset.json) |
| 通用与专属 P0 | 单独遗漏任一档，HTTP 均返回 409 和确切缺失版本，SQL 按批次 ID 读回 0 条试次。同入口祖先 P0 缺失、数据集只有旧版 P0 也得到相同结果 | [双档拒绝](missing-scoped-p0-409.json) · [祖先和旧版本](ancestor-p0-version-409.json) |
| 写权限 | 非 reviewer 能迭代授权范围内的 P1。跨属主 POST、既有 P0 的 PATCH/POST、无权来源、复现审核、冻结和取消均被拒绝。拒绝前后的样本头和版本记录一致 | [403 与数据库读回](p0-write-guard-403.json) |
| 回执身份 | 用相同候选摘要将一个 Skill 的 S8b 回执提交给另一个 Skill，HTTP 返回 409，SQL 读回 0 条试次 | [跨 Skill 回执](cross-skill-s8b-409.json) |
| 宿主终判 | HTTP 批次包含 1 个有效对。测试在独立评测库写入失败构建回执并保留服务原始 pass，HTTP 刷新后两臂均为 capability_fail，MR 入口通过数为 0，Gate 为 BLOCK | [宿主回执和 HTTP 刷新](no-pass-entry-block.json) |
| 无参数 Celery 周任务 | 2 个默认任务和 1 个异 Skill 任务共享指纹。实际执行后只产生 2 张默认归因卡，周分母为 2，模式和提案均为 0。非默认 Skill 工作台写请求返回 409 | [任务执行与读回](worker-gate-isolation.json) |

采集专项核对多仓同路径、主仓位于第二个基线位置、有无外验回执、迟到报告、未知显式 Skill 和无法解析时的游标回滚。首次绑定归属把绑定 JSON 按 SHA-256 归档，后续重放和回补继续使用第一次的归属及快照。[采集与工作台专项](targeted.log)

## 历史兼容与边界

- 带存量数据的 `0001 → 0002` 将任务归属来源回填为 `legacy_default`，恢复三个原始全局绑定。历史样本版本的 PostgreSQL JSONB 二进制和内容摘要在迁移前后相同。标准发布、纯 KB 发布及两种回滚继承了相应的 Skill 归属。[带数据升级](migration-populated.log)
- 冻结 SQL 的 SHA-256 为 `5bc9aa2f6087f6604ecdae1b3894959b6a0b6c9a44eb854dc546f2e44e7e6ee7`。KB 域、16 个 KB OpenAPI 路径、Platform A 端口和架构守卫均已对照基线。[冻结边界](frozen-boundaries.log)
- 独立空库执行 `make seed` 恢复 363 个任务、409 轮、363 条 MR、363 张卡、8 个模式、49 个 KB 成员、`ds-v1.0` 的 96 个样本，并得到 `demo-gate-09=PENDING_REVIEW`。普通 HTTP 用相同历史数据集、真实回执及 `gate_rule_version="v1"` 另行提交，得到 409、缺失 P0 清单和 0 条试次。[种子实跑](seed.log)
- 旧版 Gate 矩阵使用历史 v1 清单形状继续验证既有判定。新标准批次使用 v2 选样策略。注册时的 `skill_id` 与 `platform_a_name` 固定，归档名称继续受唯一约束保护。

[改动文件清单](files.txt) · [手写源文件行数](source-lines.log)
