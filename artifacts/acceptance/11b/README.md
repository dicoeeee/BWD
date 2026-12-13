# 11b 验收索引 · main@5a1df2d

环境：本地 mock 外部服务、真实 PostgreSQL、MinIO、bare Git 与离线 harness。HTTP 场景经 FastAPI TestClient 请求；不是企业生产环境的联调。日志中的红灯是用同一行为断言复现缺口的记录，不是最终门禁结果。

## 最终门禁

`make test`：**1006 passed, 1 skipped, 9 warnings**（15 分 45 秒）。跳过项是未启用的 live iCode smoke；警告是 SQLAlchemy `Result.tuples()` 弃用提示。`make arch-check`：7/7 导入契约、7/7 架构测试，Ruff、mypy（179 个文件）与 ESLint 通过。`make openapi` 成功生成 API JSON 与 TypeScript；`make web-verify` 的类型检查与生产构建通过。对应原始输出：`test.log`、`arch-check.log`、`openapi.log`、`web-verify.log`。

## 从场景到证据

| 验收场景 | 证据与可核对结果 |
|---|---|
| 同指纹 2+2、归因模板、观察分母、权限、跨 Skill 合并、归档 | `workbench-{red,targeted}.log`（70 passed）；`review-scope-{red,targeted}.log`（41 passed），包括合并族的周报/手工提案和 worker 的失败隔离。 |
| S8 使用注册配置、缓存、不可自证、分层/独立、MR 专属逻辑 | `s8-{red,targeted}.log`（177 passed），`review-s8-{red,targeted}.log`（48 passed），`mr-only-skill-pass.json`。原七条 harness 单独见 `harness.log`（7/7）。 |
| 样本改绑及策略迁移资格 | `policy-fence-{red,targeted}.log`（29 passed）：先取轻量路由维度，用 Evaluation 的资格规则计算版本围栏，仅取围栏内的完整样本；历史版本也验归属。 |
| 两份真实 S8b 回执、同一冻结数据集、改绑和不可变性 | `multi-skill-isolation.json`：`batch_a`、`batch_b` 是两个标准 HTTP 批次；`cross_skill_409` 两个方向均零试次；`repo_rebind` 记录旧任务/旧批次及新任务；`missing_host_entry_block` 记录宿主终判后的阻断。`final_tag_non_mr_execution` 含 `/bin/sh` 命令、stdout 与退出码，并覆盖破坏入口的负例。 |
| Standalone 实际取包、无套件探索边界 | `standalone-skill-s8b.json` 的 `candidate_run_readback` 可与 `s8b_verify` 双向核对；`no-harness-409.json` 含探索批次及 S8b/标准批次的拒绝。宿主回归 `host-{red,targeted}.log`（67 passed）；11a 旧回执历史读与冻结试次重试见 `history-{red,targeted}.log`（17 passed）。 |
| 端到端红→绿 | `red.log`（在 5a1df2d 上运行新增的四个场景，4 failed）对照 `targeted.log`（4 passed）；首行即命令。其余各组定向日志有重叠，不应相加作为套件总数。 |
| 幂等播种、reset、旧基线 | `seed.log` 实跑两次 `make seed`；`seed-reset.log` 实跑 `make demo-reset`、隔离 legacy profile 及 11a 升级。`seed-multi-skill.json` 是库/API/Git 读回。`seed-{red,targeted}.log`（42 passed）、`review-seed-{red,targeted}.log`（36 passed）覆盖还原、归属冲突与同 Skill 基线。后者附带开发中一次行长报错；以最终 `arch-check.log` 为准。 |

## 演示计数

- 默认 profile：3 个 active Skill、1 个 archived Skill；默认 Skill 363 条历史任务，另有 1 条归档任务。`ds-v2.0` 冻结 105 个样本；独立 `demo-gate-11b=PASS`，两臂各 27 条有效试次，基线和候选各自匹配本地 Skill 的 Git 包。重复播种保留全部 54 个试次 UUID。
- `BWD_SEED_PROFILE=legacy`：1 个 Skill，363 tasks / 409 rounds / 363 MR / 363 cards / 8 patterns / 49 KB / `ds-v1.0` 96 samples；`demo-gate-09=PENDING_REVIEW`，不借新批次改变旧门禁。

## 硬边界

`schema-zero-diff.log`、`kb-zero-diff.log`、`platform-a-zero-diff.log` 分别检查受保护路径相对 5a1df2d 的已跟踪及未跟踪文件。`source-lines.log` 逐文件列出改动的 87 份手写源码、测试、配置及 fixture，最大 349 行；不含生成的 OpenAPI JSON/TypeScript。`files.txt` 为本票清单，不包含起点已有的无关未跟踪文件。
