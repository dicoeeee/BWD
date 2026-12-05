# CI 自愈诊断与修复报告

**记录信息**

| 字段 | 内容 |
| --- | --- |
| invocation_id | demo-alpha-1 |
| 请求类型 | 修复 |
| 执行模式 | local_verify |
| 处理结果 | local_verified |
| 绑定 Profile | demo-build v1，流水线注入 |
| work_dir | /job/input |
| 构建工作空间 | /job/src/alpha-core，来自作业清单 |
| output_dir | /job/result |

**仓库与候选**

| 仓库 | 源码绝对路径 | baseline_sha | 候选 fingerprint |
| --- | --- | --- | --- |
| alpha-core | /job/src/alpha-core | 59b59e4f602036fdd5e92de2f1cd0432d1e11126 | a092e5c37ec84c07015e7ae7f8a6fcad2d980fc64d3b8d68018e20ebd85854cb |

## 1. 处理结论

兼容模块误继承 Java 17 编译目标。Job 镜像执行 mvn verify 通过。中央流水线会另行注入测试编译配置，本轮未覆盖。查阅 [wiki-alpha](wiki.md)，修订 r1。如外层测试编译失败，模块负责人需复核 testRelease。

## 2. 失败与根因

失败日志记录 `release version 17 not supported`。父 POM 升级抬高了兼容模块的目标版本，Java 11 编译器无法生成 Java 17 字节码。

| 判断 | 分类路径（标准中的各级编号和名称） | 依据与未确定项 |
| --- | --- | --- |
| 初始分类 | build/toolchain | release version 17 not supported |
| 最终分类 | build/toolchain | 父 POM 升级抬高了兼容模块的目标版本，Java 11 编译器无法生成 Java 17 字节码。 |

## 3. 目标行为与修复依据

本轮执行 `standard_flow`。仅适用于仍承诺兼容 Java 11、源码未使用新 API 的模块。在兼容模块的 POM 恢复 release 11，保持新模块原有的目标版本。

## 4. 实际修改

修改 pom.xml，交付内容见 candidate.diff 与 manifest.json。

## 5. 验证结果

Job 镜像执行 mvn verify 通过。中央流水线会另行注入测试编译配置，本轮未覆盖。在 JDK 11 镜像运行 mvn verify，并用 javap 检查产物 major version 为 55。

## 6. 剩余问题与交接

如外层测试编译失败，模块负责人需复核 testRelease。查阅 [wiki-alpha](wiki.md)，修订 r1。
