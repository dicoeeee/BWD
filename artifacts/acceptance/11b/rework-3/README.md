# 11b 第 3 轮 · 旧草稿写入前预检

基线 `main@5a1df2d`，状态 `in_review`。本轮只增加种子预检和回归测试，不迁移旧草稿。

## 拒绝条件与顺序

`scripts/seed_demo.py` 在首个事务取得现有锁后、认领模式前调用 `scripts/seed_proposals.py` 的只读预检。复用播种时选择通过的 S8b 回执的查询，核对 `demo-11b-local-handoff` 和回执中已确认的唯一迁移 `demo-tier-alpha-project`。若已有 `demo-gate-11b`，还要匹配绑定回执与冻结的迁移样本及其基线、候选版本。固定资源归属冲突沿用原碰撞保护。资源全无时正常初始化，已有合规回执但尚未首冻时可继续。

旧草稿会收到“检测到不兼容旧草稿演示数据，请使用干净演示库重新初始化”。预检不认领模式、不更新样本、不准备 Git 仓库、不上传对象。

## 复现和回归

修复前后执行同一命令 `make test PYTEST_ARGS='tests/test_rework3_draft.py -vv -s --tb=short'`。每例使用隔离的 PostgreSQL、MinIO 桶与临时 Git 目录。先正常播种，再清除提案和回执中的迁移，保留已冻批次，恢复无归属标记的模式并将目标样本推进到会触发 reset 重写的 v3。

| 路径 | [修复前 2 failed](red.log) | [修复后 2 passed](targeted.log) |
| --- | --- | --- |
| seed | 失败前模式标记 0 → 8 | 拒绝，标记 0，样本 v3，全部快照一致 |
| reset | 失败前模式标记 0 → 8，样本 v3 → v4 | 拒绝，标记 0，样本 v3，全部快照一致 |

专项测试调用实际脚本及 `--reset`，另在独立库通过 [Makefile 入口](draft-make.log) 执行 `make seed`、`make demo-reset`，两项均按预期非零退出且快照相同。后者保留既有服务准备和已到 head 的数据库升级检查。

快照覆盖模式标记数、目标版本、游标、模式、提案、回执、批次清单、试次和样本版本表的行内容及 xmin，Git 树路径、修改时间与文件内容摘要，以及对象键、ETag、修改时间与大小。验证边界为这些持久化检查点，未对整库或基础设施做逐条写操作跟踪。旧草稿由构造数据复现，未原地升级旧库。

## 正常路径与门禁

- [空库](seed.log) 与 [11a 升级](upgrade-11a.log) 均执行 `make db-upgrade`、`make seed`、`make seed`、`make demo-reset`。升级组在首次当前版播种前使用 `git archive 5a1df2d` 的 11a 代码执行 `make seed`。两组每步均验证 8 条模式归属、审计列表和详情 200、11b PASS 54 次、迁移目标 v2，重放 UUID 稳定。升级组保留 09 批次原有两条试次 UUID。
- [make arch-check](arch-check.log) 7 项导入契约、7 项架构测试及 Ruff、mypy、ESLint 通过。[make openapi](openapi.log) 与 [make web-verify](web-verify.log) 通过。
- [make test](test.log) 1039 passed，1 skipped，9 warnings，耗时 1089.34 秒。
- 对照基线同时核对已跟踪差异和未跟踪文件。[schema、ORM 与 Alembic](schema-zero-diff.log)、[domains/kb](kb-zero-diff.log)、[ports/platform_a](platform-a-zero-diff.log)、[原 harness 契约](harness-zero-diff.log) 均为零差异。[累计文件清单](files.txt) 覆盖此前 11b 改动。[手写源码行数](source-lines.log) 共 91 个文件，最大 350 行，`seed_multi_skill.py` 保持 348 行。
