# 第一轮返工截图补档

第二轮返工时补入以下四组诊断截图，配对取自独立审核与第一次返工独立复验的 Playwright 原图。两次运行各自使用独立的本地 Mock 数据，批次、样本 ID 和快照值可能不同。原图按字节复制，见[来源路径和 SHA-256](comparison-sources.txt)。正式六图和原始验收日志均未替换。

| 操作 | 修复前 | 修复后 |
| --- | --- | --- |
| 默认报告发布失败 | [自动跳到新 PASS](before-batch-409.png) | [保留原批次及拒绝原因，禁用发布](after-batch-409.png) |
| 确认后 KB 再次切换 | [旧窗口完成回滚](before-kb-confirmation.png) | [拒绝旧确认，取消勾选](after-kb-confirmation.png) |
| 同名创建与 P0 冲突 | [已有样本变为 v2 草稿](before-duplicate-create.png) | [保留表单，提示 409](after-duplicate-create.png) |
| 旧窗口批量追加标签 | [显示成功，列表仍为 v1](before-append-tags.png) | [v3 同时保留对方标签和新标签](after-append-tags.png) |

追加标签的旧截图拍摄于列表刷新前。实际丢失的标签以[旧请求日志摘录](comparison-before.log)中的 PATCH 返回为准。对方已保存 `other-reviewer`，旧窗口写回的 v3 只剩 `smoke`、`newtag`。修复后的 v3 为 `other-reviewer`、`newtag`。
