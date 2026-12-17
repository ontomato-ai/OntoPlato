# 管理本体发布

工作稿可以直接发布。指定 `candidate_id` 时检查该次冻结的内容，可用于交接和稍后发布。

本体发布**读面**的统一入口，用 `op` 取发布检查或候选列表（过去分散的发布读接口已合并到这里，旧接口键不再存在）。创建候选、重新校验、正式发布是写入动作，走各自专用工具。

- `check`：省略 `candidate_id` 时只返回工作稿检查，与页面 `/governance-todos` 的工作稿治理待办一致。传入 `candidate_id` 时返回该版本的发布预检，使用与发布操作相同的门禁。汇报时写明检查范围和版本号。
- `list`：列出本体项目下的全部发布候选，并给出服务端建议的下一个版本号。
- `identity_rebuild_scope`：传 `ontology_id`，读取当前工作稿相对已发布版本的身份重建范围。可选 `candidate_id` 用于核对指定候选与工作稿一致。用返回的 `effect` 调用发布写入口的 `accept_identity_rebuild`，由用户在会话确认卡授权。

- `identity_alias_review`：传 `migration_id` 读取历史 ID 对应分析与分页清单。分析就绪后，将 `effect` 和迁移任务 ID 交给 `approve_identity_aliases`，由用户确认目标覆盖及来源稳定性。

- `identity_rebuild_sync_scope`：传已发布的 `candidate_id` 和 `target_id`，核对目标适配器解析的独立目标空间与冻结重建范围是否一致。返回的 `effect` 用于同步提交。
- `identity_rebuild_sync_status`：传 `batch_id`，读取同步状态、写入数量及重建完成凭据。

**发布可保留纯语义定义和部分模型。** 缺失或冲突的映射按告警报告。执行时隔离最小受影响单元，缺失物理身份只影响依赖它的对象或关系实例写入。既有对象身份变化会给出提示，写入实例前核对保留 ID 或全量重建策略。

**关系物化待绑定是建议，不是发布阻断**：`hint_items` 里
`relationship_definition_binding_pending` 会带 `blocks_version_publish=false`、
`blocks_data_sync=true` 和 `next_actions`。历史关系也按同一口径处理：
用户只要先建本体 → 切换 `semantic_only` / `deferred`；确实要生成关系数据 →
确认来源关系事实后重编译。不要批量重写历史关系定义，也不要用改业务映射/身份的方式绕过。

边界：
- 回答「能不能发布 / 还差什么」用 `op=check`，不要用建模完成校验的 `passed` 代替，也不要在每个建模批次后反复跑。
- 本入口只读，不创建候选、不重新校验、不发布。
