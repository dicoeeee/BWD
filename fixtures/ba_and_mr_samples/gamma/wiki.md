# 旧仓库被 Maven 的 HTTP 镜像拦截

页号 wiki-gamma，修订 r1。

适用于私仓已有 HTTPS 地址且客户端获准直连的工程。只允许统一代理的环境需先核对代理规则。

在 effective-pom 中按报错的仓库 ID 查找原始 URL，再用脱敏的 effective-settings 核对镜像。把原仓库 URL 改为经过批准的 HTTPS 地址，保留仓库 ID 以沿用已有凭据。

使用空的本地仓库重跑 verify，检查失败构件从指定 HTTPS 端点下载并通过校验。
