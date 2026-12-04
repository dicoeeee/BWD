# 01 号任务三方验收包

2026-12-03（洛杉矶）在 macOS arm64 和独立 Colima 环境完成本地验收。01 号票没有前置依赖。任务状态由[任务看板](../../../tasks/STATUS.md)记录。

## 改动与版本

| 范围 | 交付内容 |
|---|---|
| 本地基础设施 | [Compose 服务](../../../docker-compose.yml)绑定本机回环地址。PostgreSQL 16.10、pgvector 0.8.0、Redis `7.4-alpine` 使用固定镜像索引。MinIO 服务端固定为 `RELEASE.2025-09-07T16-13-09Z`，mc 固定为 `RELEASE.2025-08-13T08-35-41Z`，初始化创建桶 `bwd-artifacts`。 |
| 后端 | `backend/src/bwd/` 包含四层包结构、五个域的 facade 和私有目录。唯一装配入口 `apps/bootstrap.py` 将 PG 查询、Redis PING、S3 桶存在性检查注入 API。健康接口提供十项适配器模式，日志记录请求 ID。Python 3.12.12、uv 0.13.0 和 [uv.lock](../../../backend/uv.lock) 已验证。 |
| 前端 | React 19.2.4、TypeScript 5.9.3、Tailwind CSS 4.1.18、Node 22.23.3、pnpm 10.33.0、Vite 6.4.6。已有四层目录、五个 feature、ESLint 和离线 Chromium 配置。依赖由 [pnpm-lock.yaml](../../../web/pnpm-lock.yaml) 固定。 |
| 运行入口 | 根 [Makefile](../../../Makefile) 提供 `up`、`down`、`api-dev`、`db-upgrade`、`db-migrate`、`seed`、`demo`、`demo-reset`、`arch-check`、`test`、`openapi` 和 `web-verify`。全栈演示按基础设施、升级、准备数据、启动三进程的顺序运行。 |
| 架构守卫 | import-linter 与 grimp 检查层级方向、Port/Adapter 隔离、唯一装配入口、域 facade、域依赖顺序及轻量 CLI。ESLint 检查前端层级、跨 feature 引用和 G6 导入边界。 |

开工时目录缺少 Git 仓库元数据。补丁以改动前的文件树 `d4b5fee9e84bfb182c5d76a87c165a55140c5722` 为基线，包含源码、配置、锁文件、生成的契约和看板变更。验收目录单独列入文件清单。[逐文件清单](./files.txt) · [源码补丁](./source.patch.gz)

## 实跑命令与结果

以下 Docker 命令均在 `DOCKER_CONTEXT=colima-bwd-ticket-01` 中执行。`make demo` 使用标准 8000 与 5173 端口。单独停启依赖的 HTTP 验收使用 18080 端口。

| 实跑命令 | 验收结果 | 证据 |
|---|---|---|
| `make up` | PG、Redis、MinIO 3/3 healthy，建桶成功。容器内另实测 PostgreSQL 扩展版本、Redis PONG 和两份 MinIO 二进制版本。 | [首次构建](./cold-start.log) · [最终启动](./make-up.log) · [镜像摘要](./images.log) |
| `BWD_API_PORT=18080 make api-dev` | HTTP 断言 11/11。依次停止 PG、Redis、MinIO，均得到标出对应依赖的 503。另外两个依赖保持可用。每次恢复均回到 200。四次存活检查全部返回 200。 | [完整响应和停启命令](./live-http.log) · [API 请求日志](./api-dev.log) |
| `make arch-check` | import-linter 合约 6/6，grimp 测试 6/6，ruff 通过，mypy 检查 39 个源文件，前端 ESLint 通过。 | [正向日志](./make-arch-check.log) |
| 临时注入违规后分别执行 `make arch-check` | 5/5 按预期返回非零。覆盖 API 直连适配器、经 helper 绕过装配、跨域访问私有代码、evaluation 反向引用 workbench、KB 前端跨 feature 引用。最后一组同时验证别名导入、重导出、动态导入，全部临时文件已撤销。 | [五组文件、命令、原因与退出码](./negative-guards.log) |
| `make test` | 共 21 项通过，包含 6 项架构、8 项 HTTP 契约、4 项设置和 3 项演示数据准备测试。 | [结果](./make-test.log) · [实现前的失败记录](./test-before.log) |
| `make openapi` | 两个 GET 路径已导出，`/readyz` 描述 200 和 503。再次运行，OpenAPI JSON 与生成的 TypeScript 两份产物哈希均一致。 | [生成日志](./make-openapi.log) · [复现日志](./reproducibility.log) |
| `make web-verify` | TypeScript 类型检查、Vite 生产构建 2/2 通过。01 号为工程骨架票，页面与六张 Playwright 截图从 13 号开始验收。 | [构建日志](./make-web-verify.log) |
| `make db-upgrade`、`make db-migrate` | 工作库执行升级。在独立库 `bwd_migrate_test` 完成 upgrade、downgrade、upgrade 三步，工作库前后的表清单一致。将专用库指定为工作库会在降级前被拒绝。 | [数据库与演示验证](./demo-smoke.log) |
| `make seed`、`make demo-reset`、`make demo` | 准备 3 个本地演示裸仓库。API 返回 ready、Celery 返回 pong、Vite 首页返回 200，三进程 3/3 可用。退出后 8000 和 5173 两个端口均已释放。 | [断言日志](./demo-smoke.log) · [三进程日志](./make-demo.log) |
| `make down` | 已回收本次测试的容器和网络，停止专用 Colima 虚拟机，数据卷保留。 | [清理日志](./shutdown.log) |

关键测试位于 [HTTP 契约](../../../backend/tests/contracts/test_health.py)、[六条架构红线](../../../backend/tests/arch/test_layer_boundaries.py)、[适配器设置](../../../backend/tests/test_settings.py) 和[演示数据准备](../../../backend/tests/test_demo_seed.py)。[OpenAPI JSON](../../../contracts/api/openapi.json) 与 [TypeScript 类型](../../../web/src/api/schema.d.ts) 可分别检查接口和客户端类型。

## 适用范围与复核

- 冷启动时，Docker Hub 和 Quay 拒绝拉取本票所用的 MinIO 标签。`make up` 优先复用本地镜像，缓存缺失时从 MinIO 官方发布下载二进制，并按架构验证固定 SHA-256 后打包。隔离网络可预载镜像或在 `.env` 指定内部镜像地址。实际运行平台为 arm64，amd64 路径尚待该平台验证。[构建配方](../../../infra/minio/Dockerfile) · [官方服务端发布](https://github.com/minio/minio/releases/tag/RELEASE.2025-09-07T16-13-09Z) · [官方客户端发布](https://github.com/minio/mc/releases/tag/RELEASE.2025-08-13T08-35-41Z)
- 本次迁移往返覆盖空版本基线，seed 覆盖本地 Git 基础设施。业务表和丰富样例由 02 号票交付。企业 PG、S3、身份及其他适配器的联调属于后续阶段。
- 在当前交付目录可用 `gzip -dc artifacts/acceptance/01/source.patch.gz | git apply --reverse --check -` 核对源码补丁与工作树。两份依赖锁另经 `uv lock --directory backend --check --offline` 和 `pnpm --dir web install --frozen-lockfile --offline` 在已缓存环境中核验。[复现记录](./reproducibility.log)
