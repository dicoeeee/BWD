# 工单 13 · Web 基础组件、总览与任务审计

2026-12-14 · `in_review` · 开发基线 `main@81004ca5479a82a29cfaa029564f8cd37abf9205`。05、11b、12 均已签收。本次没有 Git 提交，等待三方验收。

## 范围

- [五菜单外壳](../../../web/src/app/Shell.tsx)提供主题持久化、可见 Skill 选择、当前发布和全局 KB 快照。只在允许的本地 mock 环境发送演示身份。切换平台 A 故障只写 `platform_a_mode`。
- [总览与周报](../../../web/src/features/overview/Overview.tsx)按 UTC 周展示任务数、分子与分母、分轮信号、优先问题模式和发布对比。选择全部 Skill 时先对齐周次，再合并计数。零分母保留 `null`，界面显示“—”。
- [任务与证据审计](../../../web/src/features/audit/Audit.tsx)按服务端分页和筛选，支持直接查任务 ID。抽屉按调用 ID 关联尝试，按轮次关联分类，按需查看报告与人工 Diff。报告缺失时禁发请求。支持 Markdown、原文和 16 KiB 截断提示。
- [共享 Diff](../../../web/src/components/diff/GitDiffPanel.tsx)用仓库与路径区分同名文件。按需加载本地 Shiki 语法，支持 XML、Markdown、YAML、JSON、Java、Python、C/C++、Shell 和 Diff。
- 菜单 ②③④ 仅保留路由占位。发布链接可定位到菜单 ④ 的 URL，未实现发布详情或发布写操作。后端、契约和原始演示种子无改动。详见[完整文件清单](files.txt)。

## 实跑与复核

| 命令 | 结果 | 证据 |
| --- | --- | --- |
| `make openapi` | 退出 0，OpenAPI 与生成的 TypeScript 类型均与基线一致 | `git diff --exit-code HEAD -- contracts/api/openapi.json web/src/api/schema.d.ts` |
| `make web-verify`（实现前） | 2 项预期失败，原页面找不到总览与审计标题。临时资源清理通过 | [红灯日志](red.log) |
| `make arch-check` | 7/7 导入契约，7/7 架构测试，Ruff、严格 mypy 219 文件及前端 ESLint 边界均通过 | [架构检查](arch-check.log) |
| 下方带环境变量的 `make web-verify` | TypeScript、Vite 构建通过。Playwright 13 passed，0 skipped，12.5 秒。13 组原始记录均为 `console.error=0 / pageerror=0 / 5xx=0 / overflow=0` | [完整验收日志](web-verify.log) · [用例](../../../web/e2e/13-web-shell-overview-audit.spec.ts) |

最终执行命令如下。

```sh
BWD_WEB_PORT=49173 BWD_API_PORT=49174 BWD_CHROMIUM_EXECUTABLE="$HOME/Library/Caches/ms-playwright/chromium_headless_shell-1234/chrome-headless-shell-mac-arm64/chrome-headless-shell" make web-verify
```

本地 PostgreSQL、Redis、MinIO 可用时可直接使用 `make web-verify`。默认自动分配两个空闲回环端口，可通过上方变量指定端口和本机 Chromium。Node 22.23.3、pnpm 10.33.0、Vite 6.4.6，Playwright 固定为 1.62.1 以匹配本机 Chromium 1234。前端票未执行后端全量测试。

[验收脚本](../../../web/e2e/verify.py)复用仓库临时数据库与桶的创建、迁移、清理和复查逻辑。运行多 Skill 种子后，在隔离库中[补入两个验收样本](../../../web/e2e/samples.py)，分别覆盖版本流水线长报告及同名跨仓变更。临时 Git 目录、平台 A 状态与打包目录在独立工作目录下。验收后 API、Vite preview 已退出，数据库和桶清理复查通过。

## 可复核的关键结果

- 默认 `ci-self-healing` 的最新可见周为 2026-W48。96 个任务产生 119 条信号，最终外验成功 76/96，首轮外验失败 15/96，其中首轮本地通过外验失败 10/96，多轮最终成功 10/10。筛选 `build/toolchain` 和 `rel-004` 后为 53 个任务，最终成功 44/53。版本对比按契约保留整周数据。
- 全部 Skill 在 W48 对旧周数据补查对齐。在 W46，逐个读取可见 Skill 后复算得到 54/80，即 67.5%。身份切换到 beta 后，选择器和列表均不再展示私有 Skill `alpha-core-version`。
- `demo-alpha` 的两轮尝试与分类数组均为空，页面如实显示。另用当周有明细的任务校验关联。第一轮请求 `artifact=report&round_no=1`，第二轮缺报告。人工 Diff 请求仅含 `artifact=human_net_diff`。冷缓存测试切换两个仓库的 `pom.xml`，确认不同内容、语法样式、分栏、单栏、复制路径和深色主题。页面监听拒绝任何跨源 HTTP 请求。
- 空结果来自真实 `release_id=rel-999` 查询，HTTP 200、`total=0`。Chromium 会把直接请求的 HTTP 403 记为资源错误。最终[权限用例](../../../web/e2e/access.tsx)在测试进程中用实际客户端请求 beta 越权访问 alpha，断言真实 403，使用相同的 React Query 状态和审计组件服务端渲染，再在 Chromium 检查错误文案和空态互斥。[原始监听](../../../web/e2e/runtime.ts)没有排除任何错误。
- 仅独立的无截图用例模拟 `mock_faults_enabled=false` 和网关身份注入，核对无演示身份头、无徽章、无开发接口探测。未连接企业 SSO 或真实平台 A。构建保留 Diff 与 C++ 语法块超过 500 kB 的提示，二者按需加载。Node 还报告终端颜色环境变量冲突提示。

## 六张真实截图

全部为 1440 × 900。截图用例访问本地 API 和真实种子库，未拦截或替换业务响应。已逐张查看，检查中文、轮次标签、主题、抽屉、空态及嵌入留白。自动检查覆盖页面宽度、主要面板边界和可见图表宽高均大于 100 px。

| 场景 | 截图 |
| --- | --- |
| 总览默认周 | [01 浅色](01-main-light.png) · [02 深色](02-main-dark.png) |
| 分类及发布筛选 | [03 筛选后](03-interactive-overview-filtered.png) |
| 双轮任务和人工 XML Diff | [04 审计抽屉](04-interactive-audit-drawer.png) |
| HTTP 200 空结果 | [05 真实空态](05-empty-state.png) |
| 隐藏导航、保留 16 px 内边距 | [06 嵌入模式](06-embed-mode.png) |
