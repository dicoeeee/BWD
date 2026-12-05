# 门户流水线沿用 pnpm 8 读取新版锁文件

页号 wiki-beta，修订 r1。

团队统一使用 pnpm 9，依赖清单没有变化。新增依赖的提交需另查锁文件。

对比流水线工具版本、packageManager 声明及 lockfileVersion。把项目的 packageManager 固定为 pnpm@9.15.0，使用工具缓存中相同版本安装。

检查 pnpm --version，冻结安装后执行测试和生产构建，锁文件应无差异。
