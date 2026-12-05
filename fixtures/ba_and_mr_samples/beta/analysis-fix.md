# CI 自愈诊断与修复报告

**记录信息**

| 字段 | 内容 |
| --- | --- |
| invocation_id | demo-beta-1 |
| 请求类型 | 修复 |
| 执行模式 | local_verify |
| 处理结果 | local_verified |
| 绑定 Profile | demo-build v1，流水线注入 |
| work_dir | /job/input |
| 构建工作空间 | /job/src/beta-web，来自作业清单 |
| output_dir | /job/result |

**仓库与候选**

| 仓库 | 源码绝对路径 | baseline_sha | 候选 fingerprint |
| --- | --- | --- | --- |
| beta-web | /job/src/beta-web | 01f7190c1652a1ff058def540143c58076091dea | a4351aa36d845a3e815328669bdd2a7c7de85b4d0f84b174767ae1764261e849 |

## 1. 处理结论

门户流水线沿用 pnpm 8 读取新版锁文件。冻结安装、18 项组件测试和生产构建均通过，锁文件未变化。本次未查询案例库。请门户维护者核对外层流水线结果。

## 2. 失败与根因

失败日志记录 `ERR_PNPM_LOCKFILE_BREAKING_CHANGE`。旧镜像默认的 pnpm 8 无法按冻结模式处理 9.0 格式的锁文件。

| 判断 | 分类路径（标准中的各级编号和名称） | 依据与未确定项 |
| --- | --- | --- |
| 初始分类 | build/dependency-resolution | ERR_PNPM_LOCKFILE_BREAKING_CHANGE |
| 最终分类 | build/dependency-resolution | 旧镜像默认的 pnpm 8 无法按冻结模式处理 9.0 格式的锁文件。 |

## 3. 目标行为与修复依据

本轮执行 `standard_flow`。团队统一使用 pnpm 9，依赖清单没有变化。新增依赖的提交需另查锁文件。把项目的 packageManager 固定为 pnpm@9.15.0，使用工具缓存中相同版本安装。

## 4. 实际修改

修改 package.json，交付内容见 candidate.diff 与 manifest.json。

## 5. 验证结果

冻结安装、18 项组件测试和生产构建均通过，锁文件未变化。检查 pnpm --version，冻结安装后执行测试和生产构建，锁文件应无差异。

## 6. 剩余问题与交接

请门户维护者核对外层流水线结果。本次未查询案例库。
