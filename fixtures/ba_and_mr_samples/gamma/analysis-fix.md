# CI 自愈诊断与修复报告

**记录信息**

| 字段 | 内容 |
| --- | --- |
| invocation_id | demo-gamma-1 |
| 请求类型 | 修复 |
| 执行模式 | local_verify |
| 处理结果 | repair_advised |
| 绑定 Profile | demo-build v1，流水线注入 |
| work_dir | /job/input |
| 构建工作空间 | /job/src/gamma-gateway，来自作业清单 |
| output_dir | /job/result |

**仓库与候选**

| 仓库 | 源码绝对路径 | baseline_sha | 候选 fingerprint |
| --- | --- | --- | --- |
| gamma-gateway | /job/src/gamma-gateway | 7f5b61f682de9b8b31aa1305ce8e1264d75b7499 | 禁修，无候选 |

## 1. 处理结论

旧仓库被 Maven 的 HTTP 镜像拦截。禁修流程未执行构建。仓库管理员批准替换后需重新验证。查阅 [wiki-gamma](wiki.md)，修订 r1。请仓库管理员确认 HTTPS 地址并完成变更。

## 2. 失败与根因

失败日志记录 `Blocked mirror for repositories`。父 POM 沿用了 HTTP 地址。Maven 在下载前将这个仓库路由到了默认阻断镜像。

| 判断 | 分类路径（标准中的各级编号和名称） | 依据与未确定项 |
| --- | --- | --- |
| 初始分类 | build/dependency-resolution | Blocked mirror for repositories |
| 最终分类 | build/dependency-resolution | 父 POM 沿用了 HTTP 地址。Maven 在下载前将这个仓库路由到了默认阻断镜像。 |

## 3. 目标行为与修复依据

本轮执行 `case_lookup_only`。适用于私仓已有 HTTPS 地址且客户端获准直连的工程。只允许统一代理的环境需先核对代理规则。把原仓库 URL 改为经过批准的 HTTPS 地址，保留仓库 ID 以沿用已有凭据。

## 4. 实际修改

策略禁止修改源码，已提交空清单。

## 5. 验证结果

禁修流程未执行构建。仓库管理员批准替换后需重新验证。使用空的本地仓库重跑 verify，检查失败构件从指定 HTTPS 端点下载并通过校验。

## 6. 剩余问题与交接

请仓库管理员确认 HTTPS 地址并完成变更。查阅 [wiki-gamma](wiki.md)，修订 r1。
