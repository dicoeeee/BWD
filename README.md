# BWD · Build Weakness Dictionary

[![BWD CI](https://github.com/dicoeeee/BWD/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/dicoeeee/BWD/actions/workflows/ci.yml)

BWD 帮助构建团队复盘 CI 自愈任务。团队可以从一条外验失败记录查到每轮报告和人工修改，整理成知识或 Skill 修订，再用同一批样本对比新旧版本，决定能否发布。

**[图文使用指南](docs/guide/README.md)　·　[用户体验审视与改进方案](docs/ux-review.md)　·　[接口操作索引](docs/guide/06-operations.md)　·　[验收与上线状态](tasks/STATUS.md)**

![BWD 总览与周报，演示数据](docs/guide/images/overview.png)

## 离线阅读

在 [最近一次通过的工作流](https://github.com/dicoeeee/BWD/actions/workflows/ci.yml) 中下载 `BWD-Guide` 并解压，打开 `BWD-Guide.html`。也可在安装好指定版本的 Node.js 和 pnpm 后，运行 `make guide` 生成 `.local_runtime/guide/BWD-Guide.html`。正文、体验报告和 28 张可放大的截图都已内嵌。访问演示链接需要本地服务，查阅源码链接需要仓库权限。

## 本地启动

准备 Git、Make、Docker Compose v2、Python 3.12 与 uv、[指定版本的 Node.js](web/.node-version) 和 [pnpm](web/package.json)。在仓库根目录运行以下命令。首次安装需能获取依赖和镜像。

```sh
make demo
```

打开 [本地工作台](http://127.0.0.1:5173/overview)，选择演示身份 `reviewer`。先按 [第一次使用](docs/guide/README.md) 走一遍只读流程。按 Ctrl+C 停止应用，`make down` 停止容器。默认配置只适用于本机演示。

一期 01–16 票已完成本地验收。企业系统接入、真实数据影子运行、发布切换和队列迁移仍需通过 E1–E3。请勿把演示成绩用作生产指标。

## 持续集成

[GitHub Actions](.github/workflows/ci.yml) 在推送到 main、提交拉取请求和手动触发时运行。三个检查独立执行，使用锁定依赖和本地模拟服务。流水线只做验证，不执行企业发布。

| 检查 | 本地复现 | 检查重点 |
| --- | --- | --- |
| contracts | `make arch-check`、`make openapi`，再对两个生成文件执行 `git diff --exit-code` | 分层、类型、静态检查、OpenAPI 与前端类型一致 |
| backend | `make up`、`make db-migrate`、`make test-parallel TEST_WORKERS=2` | 专用临时库迁移往返、全量回归、节点完整性与清理。保留完整 Git 历史以回放旧版种子 |
| web | `make up`、`make web-deps`、`pnpm --dir web exec playwright install chromium`、`make web-verify` | 类型、生产构建、真实后端浏览器正反向场景和控件布局。Linux 还需浏览器系统依赖和中文字体 |

contracts 还会运行 `make guide`，检查章节链接、图片尺寸与 HTTP 清单，生成的离线手册保留 30 天。远端每次运行保留后端分片报告、日志和本次新生成的浏览器截图 7 天。可选实机 iCode 用例默认关闭。日常开发先读 [仓库指南](AGENTS.md)、[架构](docs/architecture.md) 和 [增量测试规则](docs/test-affected.md)。本地运行 Web 验证会重新生成验收目录中的图片，提交前请核对差异。
