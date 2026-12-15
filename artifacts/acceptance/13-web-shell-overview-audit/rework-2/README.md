# 工单 13 第 2 轮收口 · Git 引号路径和纯权限变更

2026-12-14 · `main@81004ca` 第 1 轮待验收工作区 · `in_review` · [本轮清单](files.txt)

**真实 Git 补丁中的 3 个文件均可单独选择，逐个点击复制并回读剪贴板，结果与原路径一致。** 纯权限变更显示旧、新模式，YAML 使用本地 Shiki 高亮，三份预览无串行。

## 红灯与复验

[独立回归](../../../../web/e2e/13-quoted-paths.spec.ts) 在临时目录创建 a、b 两棵文件树，用实际的 Git 生成[混合补丁](mixed-git.diff)。红绿两次日志中的补丁逐字节相同。测试只在本机 Vite 页面挂载生产组件 `GitDiffPanel`，未拦截业务 API，也未改写演示归档。

```sh
git -c core.quotePath=true -c core.fileMode=true diff --no-index --no-prefix --no-ext-diff --no-color -- a b
```

- [修复前](red.log) 既有 20 项通过，新增 2 项均失败。选择器仅列出 `notes.txt` 和八进制路径的 YAML，漏掉了只改权限的脚本。
- [修复后](web-verify.log) 第 1 项覆盖 Git 引号、UTF-8 八进制字节、反斜杠、双引号、制表符及其他常见转义、增删文件和独立文件头。第 2 项检查真实补丁的文件顺序、内容、复制和高亮。
- 三种文件头共用解码逻辑，选取目标路径后去除成对的 Git 前缀。删除文件取旧路径。无正文的条目直接从 `diff --git` 取名。预览只转换显示文本，原补丁保留。无效 UTF-8 字节组保留原转义，避免不同文件名被替换成相同字符。

| 组件实截图 | 修复前 | 修复后 |
| --- | --- | --- |
| 选第二项 | [漏掉脚本，第二项已是 YAML](before-mode.png) | [构建.sh，100644 → 100755](after-mode.png) |
| 选最后一项 | [显示八进制路径](before-yaml.png) | [配置.yaml，保留高亮](after-yaml.png) |

## 验收命令与结果

在仓库根目录执行。红灯阶段先运行同一条 `make web-verify`，修复后依次执行以下命令。

```sh
make arch-check
BWD_WEB_PORT=49173 BWD_API_PORT=49174 BWD_CHROMIUM_EXECUTABLE="$HOME/Library/Caches/ms-playwright/chromium_headless_shell-1234/chrome-headless-shell-mac-arm64/chrome-headless-shell" make web-verify
```

- [架构检查](arch-check.log) 导入契约 7/7、架构测试 7/7、Ruff、mypy 219 文件和 ESLint 均通过。
- [前端验收](web-verify.log) 类型检查、生产构建通过，Playwright **22 passed**。1 项解析测试及 21 项浏览器测试。21 条浏览器记录的 console.error、pageerror、HTTP 5xx、overflow 均为 0。38 次控件边界检查无违规。临时服务已停止，数据库与存储桶清理已验证。
- 构建日志保留 Vite 大分块提示和 Node 终端颜色变量提示。浏览器无外部 HTTP 请求。
- 本轮仅前端，后端、契约、迁移及既有测试与本轮开始时的工作区逐文件 SHA-256 一致。未重跑后端全量，未提交 Git，未开启工单 14。

## 六张标准截图

既有用例使用隔离的真实本地 API 和种子数据。下图均来自本轮最终运行，已逐张复核 1440×900 画面，文件哈希与第 1 轮对应截图一致。上方组件对照图单独归档。

[浅色总览](01-main-light.png) · [深色总览](02-main-dark.png) · [周报筛选](03-interactive-overview-filtered.png) · [审计抽屉](04-interactive-audit-drawer.png) · [真实空态](05-empty-state.png) · [嵌入总览](06-embed-mode.png)
