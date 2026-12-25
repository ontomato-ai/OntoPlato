# 2026-12-25 · 纯语义关系 ontomap 与映射来源变更

- 旧仓库 12-24/25 的修复需要按融合版架构适配，不能整笔 cherry-pick：权限种子与首次基线在融合版已有不同实现，直连 ontomap 与映射规则编译仍缺对应修复。
- passthrough JSONRule（数据库直连 ontomap）对 `semantic_only`/`deferred` 关系应保留一条只有 `fromClass`、`toClass`、`desc` 的语义边。它们没有实例数据，不得生成 `fromField`/`toField`、物理 `rid_*` 列或 many-to-many 联接视图；摘要分开计数 `relationship_count` 与 `semantic_relationship_count`。
- 标准 SmartQA JSONRule 本来就遍历全部关系；验收不能只测标准路径，必须单独覆盖直连 builder 和问数回读。
- 旧冻结计划的 `data_sync_skips` 可能遗留纯语义/暂缓关系的跳过回执；`data_sync_skip_receipts` 应忽略它们，但保留真正未就绪的物化关系。端点对象被跳过时，暂缓关系仍归因为物化意图，而不是关系端点跳过。
- 单来源 simple 映射规则（direct/type_cast/date_format 等）的 `source_refs` 必须参与规则是否重编译的比较。原映射把来源列改名后，目标、类型和转换步骤可能完全一样，只比这些字段会误把旧 IR 判为 unchanged。
- 批量编译生成新规则版本后要刷新对象关系绑定，否则关系连接投影仍固定旧 `rule_version_id`/来源列；刷新只改执行产物，不改业务定义或用户映射意图。来源三元组按 `(datasource_id, table_name, field_name)` 比较，忽略可选展示名称。
- 回归测试至少覆盖：语义边回读、无物理列/视图、deferred 与 many-to-many semantic、混合物化/语义计数、旧冻结跳过项过滤且保留 pending、来源字段改名触发重编译与无关元数据不变。
