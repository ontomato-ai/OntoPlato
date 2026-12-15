# 回读本体状态

回读对象、属性和映射，也可按来源表或业务对象反查已建的合并中间表（scope=compositions），区分草稿、快照和已生效映射。
**新增读面加 `scope`，不新增工具**——模型只需要认识这一个入口。

- `summary`：对象/关系/域/字段映射计数与整体摘要（含 `scope` 回显与发布态摘要）；覆盖默认只回紧凑计数，需完整逐表/逐字段明细时传 `include_coverage_details=true`。
- `compositions`：从 `source_tables`（如 `["12::task_a","12::task_b"]`）、`entity_key` 或业务名 `q` 查找；无需知道对象键或身份字段。按 `next_offset` 翻页。`planned_attribute_bindings` 是草稿意图；`snapshots[].active_attribute_mappings` 才是当前有效的字段映射（含实际消费对象，可与草稿目标不同；超过 100 项用对象详情继续回读）。只命中部分来源、旧计划快照或缺失目标时，不自动选中或重建。对象名未命中，按 `lookup.source_table_examples` 中对应的来源单独反查，不带 q/entity_key。无结果也不能证明没有业务对象，再查对象列表。
- `keyed_lookup_preview`：用 `keyed_lookup` 预览已有属性的按键取值。指定对象、属性、有序主表键、关联表及匹配键、返回字段和 `cardinality`。回执包含样本、匹配统计、目标类型支持与提交指纹。
- `entities` / `search`：按 `q` 搜索对象列表。
- `entity_detail`：单个对象详情（传 `entity_key` 或 `entity_id`），以 `entity_type` 回读普通业务对象/业务关联实体分类；纯技术桥表不属于对象清单，应查询关系的 `relationship_mapping`。**对象的属性在这里**（没有 `attributes` 这个 scope）；要一次读多个对象的属性用「读取本体对象详情」的`entity_keys`/`entity_ids` 批量参数。
- `relationships`：关系列表；每项返回 `relationship_definition`（业务关系意图/匹配条件）与 `relationship_mapping`（可为空的独立桥表执行绑定），以及 `materialization_status`（当前实例物化状态）。定义/绑定描述业务契约，物化状态描述当前执行与验证情况，三者不可互相推断或替代。
- `domains`：业务域列表。
- `revisions`：语义修订列表（新→旧，含修订号、内容哈希、规模计数、`is_latest`），并给出 `latest_revision_id`。
- `evidence_analysis`：建模决策留痕/依据档案快照。
- `modeling_report`：已持久化的建模报告（可传 `report_id`）。
- `decision_feedback`：建模决策反馈。
- `generation_context`：固定本体修订的生成上下文（需 `ontology_revision_id`）。
- `unassigned_entities`：未分域对象。
- `progress`：建模写入进度（源字段覆盖/处置计数、write_ontology/execute/batch_write 次数、模型请求耗时、低效原因与换路建议）；只读，不自动切换工具。返回里的 `unhandled_field_details` 是可执行源字段清单（最多 50 条 + truncated 计数），`attribute_without_source_details` 是“属性无来源”另一类缺口；`metric_contract` 给出公式：`source_field_coverage = mapped/total`，`source_field_disposition = handled/total`（handled=mapped+ignored+unresolved）；`modeled_rate_internal` 是门禁口径，**不是字段覆盖率**，ignored 只提升处置率。

常用参数：`limit`（默认 20，最大 200）、`offset`、`q`（搜索词）、`entity_key`/`entity_id`、`entity_keys`/`entity_ids`（批量对象，最多 50）、`report_id`、`ontology_revision_id`（generation_context 必填）、`scope_entity_keys`。读页不要靠猜字段名；用这些显式参数分页。

`revisions` 视图的用途与边界：

- 需要「固定本体修订」的能力（样例数据生成、需要可复现事实边界的校验）**先读这里拿 `latest_revision_id`**，不要盲目固化一份新的；`usage.fixed_revision_id` 就是可直接使用的那个 ID。
- 用来判断「工作稿改过之后有没有重新固化」：比较最新修订的 `content_hash` 与当前工作稿。
- **不返回整份快照**（体积）；需要快照走导出类能力。可用 `limit` 限制返回条数（默认 20、上限 100）。
- 没有修订时返回空列表 + `hint`（怎么先固化一份），**不是错误**：没有修订 ≠ 没有本体。
- 想看**已发布正式版本**或发布候选：那是发布链路的读面，不是这里。

只读，不改本体。
