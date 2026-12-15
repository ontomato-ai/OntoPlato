# 调整本体建模范围

把数据源里的表或字段排除出 / 重新纳入本体建模范围，是「脏表/脏字段不参与建模」的治本手段。排除后，引用这些来源的字段映射、身份规则、关系连接与知识采纳会进入范围冲突清单，需在 `apply_modeling_scope_operations`（resolve_conflicts）或重新编译映射规则时一并处理。

- `op=read`：返回当前范围（每张表/字段的 include/exclude 生效态）、冲突清单与冲突摘要。
- `op=exclude_table` / `exclude_field`：需要 `datasource_id` + `table_name`（字段另需 `field_name`）+ `reason`；把目标排除出建模范围。
- `op=include_table` / `include_field`：重新纳入；若父级（表/数据源）仍被排除，必须给 `reason`（作为参与例外）。
- 本工具在内部完成 preview → apply 两步，一次调用落地；返回 `data.scope_hash`、`data.revision` 与 `data.conflict_summary`。
- 使用前建议先 `op=read` 拿到当前范围与 `revision`，避免对已被排除的目标重复操作；落地后重新评估建模完成度。

若返回 not_applied 和 apply_args，范围并未保存。用所给固定修订和参数继续应用，由平台展示一次真实用户选择；不要自行补 confirmed 或用聊天文字代替。
