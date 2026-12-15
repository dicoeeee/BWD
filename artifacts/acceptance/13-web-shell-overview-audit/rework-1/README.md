# 工单 13 · 第 1 轮返工复验

本轮基于 `main@81004ca5479a82a29cfaa029564f8cd37abf9205` 上的工单 13 待验收工作区。4 项 P1 均先复现后修复，状态保留为 `in_review`，未提交 Git。详见[本轮改动清单](files.txt)。

## 复现与复验

| 问题 | 修复前 | 本轮结果 | 截图 |
| --- | --- | --- | --- |
| P1-1 · 缺少分类 | 2026-W46、分类待定、rel-002 从周报 6 条下钻到 0 条 | 两端均为 6 条，包含 demo-alpha、demo-beta、demo-gamma 和 3 条历史任务 | [修复前](before-unknown.png) · [修复后](after-unknown.png) |
| P1-1 · 跨轮变更 | 旧分类在周报命中 1 条，审计命中 2 条 | 旧分类只命中 web-stable，新分类只命中 web-change | [修复前](before-history.png) · [修复后](after-history.png) |
| P1-2 · 普通 unified diff | 修改、新增、删除混在同一文件 | 识别 3 个文件。正文中看似文件头的两行留在 notes.txt。逐个切换文件，断言本文件内容存在、其他文件内容不存在 | [修复前](before-web-plain.png) · [修复后](after-web-plain.png) |
| P1-2 · 跨仓同名文件 | 无文件选择器，整段退回原文 | 2 个仓库共 4 个文件，分别核对两个 notes.txt、added.txt、gone.txt | [修复前](before-web-grouped.png) · [修复后](after-web-grouped.png) |
| P1-3 · 人工 Diff 归属 | MR 主仓 alpha-core 被当作实际修改仓 | MR 标识仍属 alpha-core，文件选择器显示 alpha-utils / pom.xml，另核对只有范围、只有文件清单和缺少归属证据三种情况 | [修复前](before-sibling.png) · [修复后](after-sibling.png) |
| P1-4 · 日期筛选 | 按钮内容宽 187 px，可用宽度 157 px，左侧被导航挡住 | 日期单占一行，完整显示起止日期和 UTC，移除后 URL 同步清空日期 | [修复前](before-dates.png) · [修复后](after-dates.png) |
| P1-4 · 在线发布 | 长 ID 内容宽 269 px，超过 224 px 的可用区域，挤压相邻胶囊与 KB 快照 | 三个 Skill 同时在线，两个 ID 与生产格式一致。单行省略、悬停显示完整值。两个长 ID 的完整链接均经断言，实点跳转核对 Skill 与发布 ID | [修复前](before-releases.png) · [修复后](after-releases.png) |

### 实现与边界

- [审计查询](../../../../backend/src/bwd/domains/collector/_internal/audit.py)和[周报事实读取](../../../../backend/src/bwd/domains/workbench/_internal/facts.py)共用 Collector 门面导出的 SQL 表达式。对每个任务先去除主分类两侧空白，排除空值与“分类待定”，按轮次降序、同轮失败对象序号升序取第一条，无有效记录时回填“分类待定”。审计在授权范围内完成过滤，再计算总数和分页。[接口测试](../../../../backend/tests/collector/test_entries.py)还覆盖多种空白、不同作用域、周边界、跨发布隔离、每页 2 条及末页之后的空页。
- [Diff 解析](../../../../web/src/components/diff/patch.ts)按 hunk 两侧剩余行数识别边界，支持独立文件头、Git 头、仓库头、零行、默认行数和末行无换行标记。[仓库推断](../../../../web/src/features/audit/repositories.ts)优先使用归档对象和实际修改清单，证据不足时保留路径，不猜测主仓。显式仓库头具有最高优先级。
- [控件检查](../../../../web/e2e/controls.ts)校验父子边界、相邻控件相交、文本实际范围、滚动尺寸和可点击区域。长文本省略须保留可见宽度和包含完整值的标题。[前端复验用例](../../../../web/e2e/13-rework.spec.ts)均使用本地 API、临时库和 MinIO 的真实响应。
- 原始演示种子未修改。[补充样本](../../../../web/e2e/samples.py)仅写入此次验收的临时资源。新增的跨轮任务归属 web-r1，未改变 W46 的 rel-002 队列。另两条在线发布采用 `rel-` 加 32 位十六进制 UUID，保留默认 Skill 的 rel-004。
- `contracts/db`、`backend/src/bwd/kernel/models`、`backend/alembic` 和 `backend/src/bwd/ports/platform_a.py` 相对基线零差异。工单 13 全部手写源码最长 327 行，本轮修改的源码最长 278 行。菜单 ②③④ 仅保留占位，未开启工单 14。

## 验收命令

| 实跑命令 | 结果 | 日志 |
| --- | --- | --- |
| 先执行 `make test PYTEST_ARGS='tests/collector/test_entries.py -k drilldown'` 与下方前端命令 | 后端 5 项失败，前端新增 7 项失败，原有 3 项也被新控件检查拦截 | [红灯日志](red.log) |
| `make test PYTEST_ARGS='tests/collector/test_entries.py tests/workbench/test_weekly.py tests/workbench/test_attribution.py'` | 28 passed | [定向回归](focused.log) |
| `make arch-check` | 导入契约 7/7，架构测试 7/7，Ruff、严格 mypy 219 文件和 ESLint 通过 | [架构检查](arch-check.log) |
| `make openapi` 与 `git diff --exit-code 81004ca -- contracts/api/openapi.json web/src/api/schema.d.ts` | 两份生成物均逐字节一致 | [生成日志与摘要](openapi.log) |
| 下方 `make web-verify` 命令 | 类型检查、构建通过，Playwright 20 passed，0 skipped，14.9 秒。20 组原始计数均为 0，35 次控件检查均为 0 违规，临时资源清理通过 | [前端验收](web-verify.log) |
| `make test-parallel` | 最终代码 6 进程执行一次，**1,329 passed，1 skipped，0 warnings**。可选 live iCode 烟测未启用。1,330 个节点逐一执行，3,989 条阶段记录一致，零遗漏和重复，收集及所有进程清理通过 | [逐项复算摘要](parallel-summary.log) · [运行日志](test-parallel.log) |

```sh
unset PYTEST_ARGS PYTEST_ADDOPTS PYTEST_PLUGINS PYTHONWARNINGS
BWD_WEB_PORT=49173 BWD_API_PORT=49174 BWD_CHROMIUM_EXECUTABLE="$HOME/Library/Caches/ms-playwright/chromium_headless_shell-1234/chrome-headless-shell-mac-arm64/chrome-headless-shell" make web-verify
```

## 标准截图与验证范围

6 张标准图均由本轮 Playwright 重新抓取，未拦截或替换业务响应。与首次验收的对应图逐字节相同。全部 20 张 PNG 均为 1440 × 900，7 对差异图均有变化。[逐图校验](screenshots.log)

[01 浅色总览](01-main-light.png) · [02 深色总览](02-main-dark.png) · [03 筛选](03-interactive-overview-filtered.png) · [04 人工 Diff](04-interactive-audit-drawer.png) · [05 真实空态](05-empty-state.png) · [06 嵌入](06-embed-mode.png)

页面监听未过滤任何控制台错误、未捕获异常或 HTTP 5xx，并拒绝跨源 HTTP 请求。沿用首次验收的独立 403 测试，在测试进程发出真实请求并用相同审计组件服务端渲染。只有无截图的 mock 开关关闭用例模拟就绪与网关注入。未联调企业 SSO 或平台 A。Vite 仍提示按需加载的 Diff 和 C++ 语法包体积较大，Node 有终端颜色配置提示。
