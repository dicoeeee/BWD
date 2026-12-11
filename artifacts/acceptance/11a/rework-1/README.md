# 11a 第 1 轮收口返工

基线为 `main@8dc3bcd`。工单和总表均为 `in_review`，等待三方收口复验。本轮在上一版未提交的 11a 实现上修复 3 项 P1 和 2 项 P2。[本轮文件清单](files.txt)

## 五项复验

| 问题 | 修复后的实跑结果 |
| --- | --- |
| 未完成宿主核验的试次 | 两个候选试次在评测服务中均为 `pass`。测试让评测端口暂时无法返回冻结数据集和精确样本版本。批次详情和单次查询均返回 `inconclusive`，MR 入口、通用 P0、专属 P0 通过数从 2、1、1 降为 0、0、0，Gate 为 `BLOCK`。恢复读取后通过数回到 2、1、1。独立试次已有的清单违规仍显示 `capability_fail`。[原始试次与 HTTP 响应](missing-version.json) |
| 外验切换 | 同一轮重放 A 保留其成功回执。切换到 B 并省略状态时，数据库读回 B 的状态为 `null`，任务的 `SINGLE_ROUND_CLEAN_PASS` 同步清除。B 的成功回执晚到后该标签恢复，C 的失败回执产生 `LOCAL_PASS_OUTER_FAIL@round1`。[逐次采集读回](outer-run-replacement.json) |
| Skill 目录 | `skill_dir`、`eval_dir`、`sealed_evidence_path` 分别指定仓库内普通文件、已检入测试 Git 仓的目录软链接或经过软链接的子路径时，创建和更新均返回 409。S8b 与标准批次也检查已登记目录。对新提交和模拟旧版已存的错误配置，已批准的提案均停在 `approved`，即使持有此前有效的 S8b 回执也派发 0 条试次。[注册请求](file-suite-admission.json) · [旧记录与真实回执](stored-file-suite.json) |
| Skill 与绑定标识 | 两类 ID 分别验证 13 种不合法输入，均返回 422，列表读回无新增记录。用 `编译.v2_1-rc` 和 `alpha.项目_1` 注册后，Skill 详情、列表、绑定列表及两类 PATCH 均可访问。OpenAPI 的 5 个 ID 字段、6 处路径参数已同步。[Skill ID](skill-id-validation.json) · [绑定 ID](binding-id-validation.json) · [生成物核对](frozen-boundaries.log) |
| 0002 迁移编码 | 迁移以 UTF-8 读取 SQL。在独立测试库和迁移副本中，以 `LC_ALL=C`、`PYTHONUTF8=0` 执行 Alembic，写入并准确读回中文表注释，0002 未触发默认编码警告。[编码回归](targeted.log) · [专用库往返](db-migrate.log) |

## 回归与门禁

修复前第一批为 **9 failed，1 passed**，通过项是合法 ID 的往返对照。补充的 **4 个反例均失败**，其中两条演示用普通文件通过 S8b 并派发 2 条试次。修复后本轮专项 **14 passed**，包括真实 Git 软链接对照。[首次红灯](red.log) · [补充红灯](red-edge.log) · [修复后逐例结果](targeted.log)

| 命令 | 结果 |
| --- | --- |
| `make arch-check` | 7 项导入契约、7 项 grimp 测试通过。Ruff、mypy（174 个文件）、前端 ESLint 通过。[日志](arch-check.log) |
| `make db-migrate` | 专用 `bwd_migrate_test` 库完成 `public / legacy_eval` 表数 25/4 → 0/0 → 25/4 的往返。[日志](db-migrate.log) |
| `make openapi` | 重导 OpenAPI 与 TypeScript 类型，两次生成的两份文件均逐字节一致。[日志和 SHA-256](openapi.log) |
| `make web-verify` | TypeScript 类型检查与 Vite 生产构建通过。[日志](web-verify.log) |
| `make test` | **978 passed，1 skipped**，耗时 946.62 秒。跳过项为可选 live iCode 实机烟测。[全量测试日志](test.log) |

加入真实 Git 软链接用例前的完整套件为 977 passed、1 skipped。唯一跳过项是按环境开关启用的 live iCode 烟测。[首次全量日志](test-before-symlink.log)

另行复跑 30 项历史兼容回归，覆盖宿主门禁、无参数 Celery 周任务、符号链接、采集、S8b、带历史数据的迁移、Schema 对照及 ANTI-02。仅含四张 `legacy_eval` 业务表的独立契约套件 19 项通过。[兼容回归](compatibility.log) · [单 Schema 契约](legacy-eval-isolation.log)

冻结的 0001 SQL、KB 域及 Platform A 端口已逐字节对照基线，16 个 KB OpenAPI 路径及其引用的 45 个 Schema 也与基线一致。本轮涉及 14 个手写实现与测试文件，最长 345 行。整个 11a 的 96 个手写 Python、SQL 文件最长 347 行。[冻结边界](frozen-boundaries.log) · [逐文件行数](source-lines.log)
