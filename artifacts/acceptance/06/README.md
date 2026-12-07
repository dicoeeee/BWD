# 工单 06 本地验收记录

基线为 `3dd207d`。专项测试使用 BWD 的中文夹具、真实 Git 提交和独立 PostgreSQL 测试库。用例名称中的两位数对应工单的场景编号。完整的文件改动见[改动清单](files.txt)。

## 本轮复审返工

普通 `make seed` 在构建锁内确保夹具快照就绪，已有候选基线继续由 `kb.compose` 记录。首次 seed 初始化基线和本地演示发布。显式 `--reset` 把候选基线复位到夹具，同时保留已有发布快照。对于尚无游标的旧库，普通 seed 先用当前准入规则核验历史 ready 叶快照，可用时承接它，否则用已通过准入的夹具初始化。

构建接口对解析后的完整 Git 提交组合执行当前准入校验，成功后才确认基线。命中已有 ready 快照时复用原有索引和 ID。复审用例先生成包含反向边的旧版 ready 快照，再通过 HTTP 分别提交单仓 pin 和完整组合。两次请求均返回 422，候选基线保留原值。测试逐行比较历史快照和成员，并按原 ID 回读到了原来的边。

| 回归路径 | 实测结果 |
|---|---|
| 空库首次 seed → HTTP 编辑、构建 Alpha → 普通 seed → HTTP 仅更新 Beta | 第二次 seed 前后的基线 ID、游标时间和发布快照均相同。Beta 的父快照是刚确认的 Alpha 候选，组合中包含该 Alpha 提交。 |
| 现有候选与发布下新增夹具 → 普通 seed → 显式 reset | 临时修改共享仓夹具后生成可读的新快照。普通 seed 保留两个位置，reset 将候选基线复位至新夹具，默认读取仍返回原发布。 |
| 旧库及并发 | 合法的旧库历史基线可继续继承。含反向边的旧快照可按 ID 回放，当前准入拒绝重新确认。普通 seed 与 Beta 固定提交并发时，最终基线保留 Alpha 和 Beta 的修订。 |

上述两项问题均在修复前复现，修复后 **5 项专项回归通过**。在临时裸仓、PostgreSQL 库和 MinIO 桶中实际运行 `make seed`，默认夹具两次得到 `kb-4bdf0ed58266127bafea73083e0737bd605340a68a534b9469fa84b5bcfd3ed8`，与首次交接一致。日志中的另一条快照由测试改动临时夹具后生成。[修复前日志](recheck/red.log) · [修复后日志及 seed 输出](recheck/regression.log)

凭据回归从 `make kb-ci` 入口校验真实 Git 提交，覆盖共享仓和产品仓 Markdown 正文中直接出现的 `glpat-`、`gldt-`、`glrt-`、`glptt-` 和 `glcbt-` 五种合成令牌。修复前五例全部放行。修复后五例均被拒绝，标准输出和错误输出均无令牌原文。对照用例将 HEAD 推进到含令牌的提交，再固定到只写前缀、脱敏示例和环境变量占位符的旧提交，CI 通过。共 **6 项回归通过**。[修复前日志](recheck/credentials-red.log) · [修复后日志](recheck/credentials.log) · [CI 回归用例](../../../backend/tests/kb/test_admission.py)

| 本轮实跑命令 | 结果 | 日志 |
|---|---|---|
| `make arch-check` | 7/7 架构契约、7/7 架构测试，112 个文件通过 mypy，Ruff 与 ESLint 通过 | [架构检查](recheck/arch-check.log) |
| `make test` | **419 passed，1 skipped**，耗时 316.35 秒。跳过项为可选 iCode 实机烟测 | [全量测试](recheck/test.log) |
| `make kb-ci` | 3 个仓的固定提交通过，共 49 个成员、30 个受控词表节点 | [静态准入](recheck/kb-ci.log) |
| `make web-verify` | TypeScript 类型检查和 Vite 生产构建通过 | [前端校验](recheck/web-verify.log) |
| `make openapi` | OpenAPI JSON 和前端类型生成成功，复核前后两份产物的 SHA-256 各自一致 | [接口生成](recheck/openapi.log) |
| `make seed` | 本机普通 seed 返回上述默认夹具快照，含 46 篇文档及 3 份关系文件 | [演示数据](recheck/seed.log) |

## 两项 P1 返工

| 评审问题 | 修复与回归证据 |
|---|---|
| 产品仓关系文件可以声明从公共仓指向产品仓的边 | 静态 CI 先按声明仓解析两个端点的实际命名空间，再校验有向边。覆盖公共仓、产品仓两处声明位置，覆盖 `shared:`、仓全名与仓内相对引用。同仓边、产品指向公共仓的边、产品仓声明的公共仓内部边均通过。 |
| 复用旧 ready 快照后，后续增量构建又选回较新的 Alpha 提交 | 复用 `sync_cursors` 的 `kb.compose` 行保存最近确认的快照 ID。在同一把构建锁内读取基线，新建快照时将 ready 状态和确认位置一并提交，复用已有 ready 快照时只更新确认位置。旧库首次使用原有 ready 叶快照承接历史。 |

顺序测试在回退 Alpha 后插入一次构建失败，再从新建的 KB 实例仅更新 Beta，所得组合仍保留原 Alpha。并发测试预先构建 Alpha、Beta 两个版本的四种组合，让两个 worker 同时固定不同仓的提交。两次请求均复用已有快照，后续仅更新 Beta 时仍继承已确认的 Alpha。测试对比了操作前后的历史快照整行和全部成员行。

修复前 4 项用例复现了两项 P1，3 项对照用例通过。修复后同一组 **7 passed**。[修复前日志](rework/red.log) · [修复后日志](rework/regression.log)

实现改动位于静态校验器与快照索引器。测试使用真实 Git 提交和临时 PostgreSQL 库，seed 回归另外核对了构建确认位置与已有任务游标共存。[静态准入测试](../../../backend/tests/kb/test_admission.py) · [组合快照回归](../../../backend/tests/kb/test_composition.py) · [seed 回归](../../../backend/tests/test_demo_seed.py)

| 返工后实跑命令 | 结果 | 日志 |
|---|---|---|
| `make arch-check` | 7/7 架构契约、7/7 架构测试，112 个文件通过 mypy，Ruff 与 ESLint 通过 | [架构](rework/arch-check.log) |
| `make test` | 408 passed，1 skipped，耗时 281.19 秒。跳过项为可选 iCode 实机烟测 | [全量回归](rework/test.log) |
| `make kb-ci` | 3 个固定提交、49 个成员、30 个受控词表节点通过 | [静态准入](rework/kb-ci.log) |
| `make web-verify` | TypeScript 类型检查和 Vite 生产构建通过 | [前端兼容性](rework/web-verify.log) |

## 七项验收场景

| 场景 | 实测结果 |
|---|---|
| 1 · 同一 blob 跨仓 | 复制同一案例到公共仓和产品仓后，内容表只有一行，摘要向量为 512 维。两个案例的 `HAS_PITFALL` 分别指向各自仓内的反例。 |
| 2 · 改名与删除 | 新快照返回新路径并保留原 blob SHA，删除的节点仍可在旧快照回读。历史 Diff 能显示改名和删除。 |
| 3 · 单独删除声明 | 两端案例的 blob SHA 均保持一致。移除 `cross_links.yaml` 中的冲突声明后，只有旧快照返回这条边。修改词表名称后，两个快照也各自返回对应版本的名称。 |
| 4 · 同编号案例 | 公共仓与 Alpha 均含 `CASE-0001`。按仓读取分别返回自己的全限定 `node_ref` 与正文。 |
| 5 · 并发、失败重试与 PAT 锚点 | 相同提交组合并发构建收敛到同一快照。两个产品仓各自提交后，后生成的快照同时包含两次更新。写入内容后注入故障，四张派生表回滚。同一摘要重试时，独立连接观测到 `failed → building → ready`。二跳图沿 `INSTANCE_OF` 找到兄弟案例，工作台软合并后仍能回放历史 PAT。更换索引器版本生成独立的内容与边。 |
| 6 · 声明文件与端点权限 | 私有项目声明了两个公开案例之间的冲突。授权用户可见，缺少项目授权的用户在图查询、搜索结果图扩展、条目详情三个入口均看不到这条边。另测了声明位于无权仓、声明为草稿、关闭 AI 访问、端点权限与反向遍历。 |
| 7 · 静态准入与编辑冲突 | Markdown 和关系文件都必须显式声明合法权限。固定版本词表、引用方向及目标、保留前缀、封闭边类型与端点矩阵、明文凭据负例均通过。`derived_from` 保留为元数据。旧 blob SHA 再次 PUT 返回 HTTP 409。 |

专项命令 `make test PYTEST_ARGS='-vv tests/kb tests/contracts/test_kb_git.py'` 共 **46 passed**，含 42 项 KB 测试及 4 项 Git 端口契约测试。[逐项 pytest 日志](kb-scenarios.log) · [实现前的失败日志](red-test.log)

## 本地演示快照

两次 `make seed` 返回同一个快照 `kb-4bdf0ed58266127bafea73083e0737bd605340a68a534b9469fa84b5bcfd3ed8`。PostgreSQL 实际入库 15 个案例、16 篇知识、15 个反例和 3 份关系声明。裸仓位于 Git 忽略的 `.local_runtime/kb_repos/`，种子通过专用 Git 引用固定夹具版本，普通重跑保留维护者在 main 上的修改。[首次 seed](seed.log) · [重复 seed 与入库分布](seed-repeat.log)

| 成员仓 | 固定的 Git 提交 |
|---|---|
| `bwd-kb-shared` | `822c7bfde4dc394992a9644a71b82c05c25646e6` |
| `bwd-kb-alpha` | `acf210e88cd5634713ad4451b88efb23d87c7c0e` |
| `bwd-kb-beta` | `aa97a0575da0a29c972971b76dff935a37b17a13` |

通过 `make api-dev` 启动本机服务回读，演示快照为 `released / ready`。Alpha 调用者用显式快照或本地默认快照都能读到 `CASE-0001`，锚点为 `pat:PAT-DEMO-002`。Gamma 请求同一条目得到 404，Alpha 指定无权项目得到 403。[HTTP 回读日志](seed-http.log)

## 构建与接口

仓库静态 CI 可运行 `make kb-ci`，也可通过 `KB_COMMITS='仓名=完整提交SHA ...'` 显式固定共享仓和产品仓的提交。本地实跑校验了 49 个成员和 30 个受控词表节点。[独立准入日志](kb-ci.log)

索引器以 PostgreSQL 会话级锁串行合并提交组合，通过独立事务公布构建状态，再原子写入内容、声明边与成员。索引器版本 `v1-stub512` 使用确定性 512 维向量。六个 HTTP 操作覆盖快照列表与候选构建、条目详情与候选编辑、脱敏晋升 PR 和历史 Diff。晋升 PR 从公共仓固定提交派生，仅叠加请求中通过校验的公开稿。候选快照的发布切换由发布域负责。[HTTP 契约](../../../contracts/api.md) · [Git 端口契约](../../../contracts/ports.md)

## 首次交接实跑命令

| 仓库根目录命令 | 结果 | 记录 |
|---|---|---|
| `make arch-check` | 7/7 条 import-linter 契约、7/7 项架构测试、112 个文件通过 mypy，Ruff 和 ESLint 通过 | [架构](arch-check.log) |
| `make test` | 401 passed，1 skipped，耗时 208.72 秒。跳过项为配置开关控制的可选 iCode 实机烟测 | [全量回归](test.log) |
| `make test PYTEST_ARGS='-vv tests/kb tests/contracts/test_kb_git.py'` | 46 passed，涵盖 7 项验收场景 | [场景与端口明细](kb-scenarios.log) |
| `make openapi` | 生成 OpenAPI JSON 与 TypeScript 类型 | [接口生成](openapi.log) |
| `make web-verify` | TypeScript 类型检查、Vite 生产构建均通过 | [前端兼容性](web-verify.log) |
| `make seed`（两次） | 相同就绪快照，3 个 KB 仓、49 个成员 | [首次](seed.log) · [重复运行](seed-repeat.log) |
| `make kb-ci` | 3 个固定提交、49 个成员、30 个受控词表节点通过 | [Git 准入](kb-ci.log) |
