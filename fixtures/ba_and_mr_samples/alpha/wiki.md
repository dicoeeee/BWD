# 兼容模块误继承 Java 17 编译目标

页号 wiki-alpha，修订 r1。

仅适用于仍承诺兼容 Java 11、源码未使用新 API 的模块。

用 mvn -version 核对编译运行时，在 effective-pom 中定位 maven.compiler.release 的来源。在兼容模块的 POM 恢复 release 11，保持新模块原有的目标版本。

在 JDK 11 镜像运行 mvn verify，并用 javap 检查产物 major version 为 55。
