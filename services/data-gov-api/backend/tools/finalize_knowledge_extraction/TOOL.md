# 完成知识提取

对当前知识提取执行进行确定性完成检查、刷新项目知识索引，并记录本轮最新完成结果。完成状态不是后续对话的永久写入锁；新的 Harness 执行仍可继续追加或修正知识。

文档解析和物理分片已在数据接入阶段完成；本工具一次刷新结构化知识与原始文档分片索引，不需要另调分片或索引工具。

- 本轮保存过候选时使用 `mode=completed`。
- 完整读取任务依据并与现有知识比较后确实无变化时使用 `mode=no_change`，同时提供具体 `reason`。
- 服务端检查任务状态、重复属性、关系端点、依据、已引用来源字段的真实性和索引结果。
- 校验失败时按 `validation_issues` 修正候选或来源处置，再重新完成；不要用文字总结绕过门禁。

只有返回 `completion_kind=completed` 或 `completion_kind=no_change` 才表示本轮知识提取已经完成。

## 结果里的 `closure`（收尾交代清单）

完成结果带 `closure`：`ready_for_finalize`、`open_items`（逐条差集）、`required_before_finalize`（必做动作：解释差集 / 抽检已保存候选 / 写回账本），以及 `uncited_chunk_total`、`unexplained_chunk_total`、`knowledge_without_chunk_link` 等确定性计数。

- `ready_for_finalize=false` **不代表完成失败**（它已按 `completion_kind` 完成）：它表示本轮还有差集没解释，**收尾回复里必须逐项交代**，不能用一句"已抽取完成"概括。
- 差集逐条给结论（补依据 / 判为无业务信息并写明理由 / 确认为缺口留痕）；需要回原文抽检时，用文档抽取覆盖能力带 `source_id` 取 `audit_samples` 清单。
- 平台只给事实、不替你做结论；也不要把它当门禁反复重试完成调用。
