# 创建/重检本体发布

`action=create` 用于暂存工作稿或交接。直接发布工作稿可调用正式发布工具。用户需要查看冻结映射的样例时，可显式执行 `action=prepare_preview` 并传 `payload.candidate_id`。

本体发布**写面**的统一入口，用 `action` 创建候选或重新执行候选校验，替代分散的 create/refresh 两个工具。

- `create`：创建发布候选（只产生候选，不发布）。payload：`ontology_id`（可省）、`version`（如 v1.2，可省）、`description`。
- `refresh`：对已有候选重新执行发布校验，刷新校验快照。payload：`candidate_id`（必填）。
- `accept_identity_rebuild`：先用 `manage_ontology_release(op=identity_rebuild_scope)` 查看已保存工作稿的身份差异。传 `payload.ontology_id` 和预览返回的 `payload.expected_effect`。若预览指定了候选，提交也要带同一个 `payload.candidate_id`。由用户回答会话确认卡后，记录该修订的重建策略。已发布版本可在同步前完成此步。

- `analyze_identity_aliases`：传 `payload.candidate_id` 启动历史 ID 对应分析。用返回的任务 `id` 读取分析报告。
- `approve_identity_aliases`：传 `payload.migration_id` 和 `payload.expected_effect`，来源是 `identity_alias_review` 的最新回执。待分析就绪、用户核对目标 ID 覆盖与来源稳定性后，用会话确认卡记录保留历史 ID 的决定。

- `prepare_identity_rebuild_target` 使用 `payload.candidate_id` 和 `payload.source_target_id`，由目标适配器从已启用的来源目标准备独立空间。若适配器要求预先配置，按回执完成配置后预览。返回 `target_id`，随后预览同步范围。
- `start_identity_rebuild_sync`：传 `payload.candidate_id`、`payload.target_id` 和 `payload.expected_effect`，来自同步范围预览。会话确认后为已发布版本和已核验的独立目标空间发起全量同步。用返回的 `batch_id` 查询批次回执。若已返回批次 ID，先查询该批次再决定如何恢复。

边界：
- 本工具是写入/提交层，调用会受到写授权门禁约束。
- 正式发布（publish）是高风险动作，仍走独立确认工具，不并入本入口。
- 回答「能不能发布 / 还差什么」用只读入口 `manage_ontology_release(op=check)`。
