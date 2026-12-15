# 工单 13 第 3 轮收口 · 多段补丁与含空格路径

2026-12-15 · `main@81004ca` 第 2 轮待验收工作区 · `in_review` · [本轮文件清单](files.txt)

[先行失败](red.log) 记录新增 2 项失败，既有 22 项通过。[修复后](web-verify.log) 同一份测试代码 **24 项全部通过**。两次运行的 Git 补丁逐字节相同。

## 复现与实图

[回归用例](../../../../web/e2e/13-quoted-paths.spec.ts) 在临时目录创建两棵文件树，用真实 Git 生成补丁，在本机 Vite 测试页挂载生产组件 `GitDiffPanel`。以下两组 1440×900 组件截图未替换业务 API 响应。红灯运行的截图按 `before-*` 归档，绿灯输出为 `after-*`。

| 输入 | 修复前 | 修复后 |
| --- | --- | --- |
| [gradlew 类型变更](type-change.diff) | [只显示被删除的链接](before-type-change.png)，日志中同名选项有两项，React 报重复键 | [一项显示两个变更段](after-type-change.png)，单栏、分栏都能看到旧目标、120000 → 100755 和新增的两行脚本 |
| [仅改执行权限](spaces.diff) | [路径被误切](before-spaces.png)，剪贴板也得到 `build.sh b/module b/build.sh` | [完整路径](after-spaces.png)，选择器中的文件名和剪贴板均为 `module b/build.sh` |

先确定实际仓库，再按仓库与路径聚合，保留各段顺序并独立渲染行号。未加引号的同路径文件头优先匹配相同的两侧路径。重命名和复制有明确目标字段时使用该字段。已覆盖引号与八进制解码、普通多文件、跨仓同名文件及 rename/copy 目标路径。

## 验收记录

在仓库根目录先执行下方前端命令获得红灯，修复后依次执行两条命令。

```sh
make arch-check
BWD_WEB_PORT=49173 BWD_API_PORT=49174 BWD_CHROMIUM_EXECUTABLE="$HOME/Library/Caches/ms-playwright/chromium_headless_shell-1234/chrome-headless-shell-mac-arm64/chrome-headless-shell" make web-verify
```

- [架构检查](arch-check.log) 导入契约 7/7、架构测试 7/7、Ruff、mypy 219 个文件、ESLint 通过。
- [前端验收](web-verify.log) 类型检查、生产构建、1 项解析测试及 23 项浏览器测试通过。23 条浏览器记录的 console.error、pageerror、HTTP 5xx、overflow 均为 0。42 次控件检查无违规。临时服务、数据库和存储桶清理通过。日志保留 Vite 大分块和 Node 终端颜色设置提示。
- 本轮重新生成的 6 张真实后端标准截图均为 1440×900，SHA-256 与[第 2 轮已复验实图](../rework-2/README.md#六张标准截图)一致。保留原图，初次交付及前两轮 57 份证据内容不变。
- 相对本轮开始时的工作区，后端与契约目录下 379 份文件 SHA-256 全部一致。本轮仅前端，未重跑后端全量，未提交 Git，未开启工单 14。
