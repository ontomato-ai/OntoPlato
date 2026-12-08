# 批量编译映射规则

按项目、本体、范围和已持久化映射类型，确定性选择字段映射并编译为规则画布和可执行映射规则。本工具不调用大模型，也不接收或分页搬运映射 ID 清单。

## 使用边界

- `ontology` 处理当前本体；`object` 还需单个 `target_entity_key`；`attribute` 还需单个 `target_mapping_definition_id`。
- `mapping_types` 允许 `direct`、`identity`、`type_cast`、`date_format`、`null_normalize` 五个简单类型，以及 `enum_map`、`lookup_map`/`reference_enrich`、`expression`/`compute`、`regex_extract`、`split`、`concat`/`merge`、`coalesce`、`llm_structuring` 等可确定性编译的复杂类型。在 `ontology`/`object` 范围省略该参数时，工具根据当前范围内已保存字段映射自动选择全部受支持类型；`attribute` 范围仍需显式传入。映射类型来自已保存字段映射，工具不会猜测或改写类型。
- 简单类型由工具从 `field_type_evidence/v1` 值画像确定性推导；复杂类型要求字段映射已带**结构化参数**——`enum_map` 需 `semantic_mapping.enum_mappings`、`lookup_map`/`reference_enrich` 需 `semantic_mapping.lookup`、`expression`/`compute` 需 `semantic_mapping.expression`、`regex_extract` 需 `semantic_mapping.pattern`、`split` 需 `semantic_mapping.separator`、`concat`/`merge`/`coalesce` 需 `semantic_mapping.fields`、`llm_structuring` 需顶层 `semantic_extraction_profile`。缺少结构化参数的项目进入 `rejected_items`（`reason_code=missing_structured_params`），不会降级为 direct，也不会猜测参数；应由上游本体建模/字段映射阶段补齐意向后再编译。
- `direct` 只适用于源字段类型依据与目标属性类型兼容**且存储值就是目标类型的原生表示**的项目；文件源（Excel/CSV/JSON/parquet/sql/staging）的 `varchar` 只是文本承载，规范 ISO 日期/时间文本用 `date_format`、受控布尔文本（`是/否`、`true/false`、`0/1`）用 `type_cast`，数值文本同样用 `type_cast`——直连是原值透传、不解析，样本外的空串/占位符会写失败。`identity` 表示身份语义；如果依据确认文件源是稳定整数身份、目标身份属性是字符串且只需无损字符串化，本工具会保留 `identity` 并自动生成 `type_cast(string)` 执行节点。
- `compound` 读取 `semantic_mapping.steps`，按提交顺序编译到一个目标属性的 2–8 个转换步骤。`date_diff` 作为首步绑定同一数据源、同一表中有序的开始与结束字段，数值输出可接 `classify`。`classify` 读取 `semantic_mapping.classification`，用于精确值或不重叠的数值区间分类。编译成功与实际试跑通过分别读取。
- `needs_rule_generation_only=true` 时，已有可执行映射规则的规则计为复用，不会覆盖。
- 工具会复核来源、目标、身份规则、转换参数、旧人工确认标记和已有复杂规则；不符合条件的项目进入 `rejected_items`，不会降级为直接映射，也不会创建审批流、人工确认任务或外部审核状态。
- 复杂规则不再需要主 Agent 手工设计画布节点：结构化参数齐全即可由本工具确定性编译；只有参数缺失或用户要求自定义复杂逻辑时，才由主 Agent 使用 `generate_mapping_rule_canvas` 设计。对象/本体范围批量编译后，工具会对本批新增的中高风险规则自动执行一次定向样例试跑；返回的 `validation.failed_mapping_definition_ids` 和 `rejected_items` 才是后续读取范围。

返回范围内的新增、复用和拒绝项，并触发规则画布刷新。

返回 `rejected_reason_counts` / `resolution_hints` / `suggested_next_tool`。

**简单类型自动 fallback**：`direct` 或 `identity` 映射的源字段类型与目标类型不兼容、但类型依据已确认且存在确定性转换时，工具会先把字段映射自动改为 `type_cast`/`date_format` 再编译，返回 `auto_fixed_count` / `auto_fixed_items`（`auto_fixed_from` 保留原类型）。证据不足、冲突、复合身份拼接等仍拒绝并给画布建议。遇到 `direct_mapping_type_mismatch`（源/目标类型不兼容，例如 date→varchar）或复合身份标识时，**不要重复本工具**：改用 `generate_mapping_rule_canvas` 写 `type_cast`/`date_format` 节点，身份用 `identity + type_cast(string)`；复杂参数缺失也走画布。
