# 提交本体建模计划

校验并提交本体建模计划，将对象、属性、关系、业务域、业务域分配、字段映射、质量发现和建模报告写入结构化本体事实源。

本工具是内部维护/迁移/离线校验工具，不作为 Harness Agent 的默认可见建模工具。普通一键建模、AI 识别本体结构、增量建模和结构变更融合应使用对象、属性、关系、业务域、字段映射、质量发现和报告的结构化工具分批入库，再通过完成度校验收口。

## 何时使用

- 平台维护、迁移脚本或离线校验流程已经形成一份稳定计划，需要用同一套确定性校验和原子写入逻辑入库。
- 已经通过工作区文件形成完整计划，希望由同一个工具先做引用校验再提交。
- 需要先用 `validate_only: true` 检查完整计划，再决定是否提交。

## 输入约束

- 对象技术键 `entity_key`、属性技术键 `attr_key`、关系技术键 `relationship_key` 由程序确定性生成并收敛为**全小写 snake_case**（AI 只需给 `name_zh`/`name_en` 语义名）。工具写入前会归一化新键并返回 `normalized_keys`；库内既有键保持原样，后续引用统一使用最终键；属性技术键命中跨库保留字并集时加 `f_` 前缀。
- 可以直接传顶层字段，也可以传 `plan` 对象包裹完整计划。
- 如果完整计划较大，不要把 `entities`、`attributes`、`relationships`、`field_mappings` 或 `modeling_report` 序列化成长字符串塞进工具参数。先用 DeepAgents 文件能力把完整 JSON 对象写到当前项目工作区，例如 `outputs/ontology-modeling/plan-{conversation_id}.json`，再传 `plan_file_path`。工具会读取文件并使用同一套确定性校验和原子写入逻辑。
- 至少包含对象、属性、关系、业务域、字段映射、质量发现或报告之一；不要空调用。
- 写入前会做确定性引用校验：属性必须引用存在或本计划新增的对象；关系两端必须存在；业务域分配必须引用存在的对象和业务域；字段映射必须使用 `source`、`target`、`semantic_mapping` 规范对象。顶层 `source_table`、`source_field`、`target_entity`、`target_attribute`、`mapping_type` 等旧字段会被直接拒绝。
- 关系的 `relationship_key` 是本体范围内稳定唯一的关系身份，必须是简单英文标识；同一 payload 中按 M3 标识归一化后也不得碰撞。`predicate_en` 只表达业务谓词，不同端点关系可以复用同一谓词，不要求与 `relationship_key` 相同。不要传入带命名空间的 M3 技术名；稳定的英文端点语义可以作为 key 的可解释组成，但不要使用展示名称、随机值或临时序号。只有按同步服务实际归一化后 key 相同才是技术碰撞；同步服务会根据发布命名空间和 `relationship_key` 生成 M3 关系技术名。关系两端必须引用已有或本计划新增的对象。
- 本工具会先校验再写入。校验失败时不会写入半成品。
- 部分建模计划和纯语义定义均可提交。已声明的来源和引用仍按本项目事实校验。物理身份只决定依赖它的对象和关系实例能否写入。未具备稳定来源键时省略物理 `identity_rule`，记录待补依据，保留可独立提交的定义。普通编码属性和本体技术键都不能代替物理身份。
- 如果本体对象数接近来源表数，必须在 `modeling_report.object_decisions` 或顶层 `object_decisions` 中逐表给出对象边界决策。每项至少包含来源表、决策类型和业务理由；决策类型使用 `core_object`、`event_or_fact_object`、`enum_dictionary_merge`、`attribute_extension`、`relationship_evidence_only`、`technical_ignore`。缺少该决策表时工具会拒绝提交，避免机械一表一对象静默入库。
- `modeling_report` 和摘要应如实描述本轮范围及缺口。纯语义计划无需附字段映射。逐批提交时只报告已完成部分，当前阶段的缺口由完成校验单独报告。
- 本工具不替 Agent 做业务决策；对象合并/拆分、码表内嵌、关系谓词、业务域划分等理由仍由 Agent 在计划和报告中给出。

## 推荐调用形态

### 大计划文件引用

```json
{
  "summary": "提交 CRM 客户订单本体建模计划",
  "plan_file_path": "outputs/ontology-modeling/plan-conv_xxx.json"
}
```

文件内容应是完整 JSON 对象，字段结构与下方内联形态一致。

### 小计划内联提交

```json
{
  "summary": "提交 CRM 客户订单本体建模计划",
  "entities": [
    {
      "entity_key": "Customer",
      "name_zh": "客户",
      "name_en": "Customer",
      "source_refs": [{"datasource_id": 1527, "table_name": "crm_customer"}],
      "identity_rule": {
        "primary_source_table": "crm_customer",
        "source_key_fields": ["customer_id"],
        "id_expression": "crm_Customer:{customer_id}",
        "strategy": "single_table"
      }
    },
    {
      "entity_key": "Order",
      "name_zh": "订单",
      "name_en": "Order",
      "source_refs": [{"datasource_id": 1527, "table_name": "crm_order"}],
      "identity_rule": {
        "primary_source_table": "crm_order",
        "source_key_fields": ["order_id"],
        "id_expression": "crm_Order:{order_id}",
        "strategy": "single_table"
      }
    }
  ],
  "attributes": [
    {
      "entity_key": "Customer",
      "attr_key": "customerCode",
      "name_zh": "客户编码",
      "name_en": "customerCode",
      "source_field_refs": [
        {"datasource_id": 1527, "table_name": "crm_customer", "field_name": "customer_code"}
      ]
    }
  ],
  "relationships": [
    {
      "relationship_key": "order_placement",
      "source_entity_key": "Customer",
      "target_entity_key": "Order",
      "predicate_zh": "下单",
      "predicate_en": "places"
    }
  ],
  "domains": [
    {"domain_key": "sales", "name_zh": "销售履约", "name_en": "Sales"}
  ],
  "domain_assignments": [
    {"entity_key": "Customer", "domain_key": "sales"},
    {"entity_key": "Order", "domain_key": "sales"}
  ],
  "field_mappings": [
    {
      "source": {
        "datasource_id": 1527,
        "table_name": "crm_customer",
        "field_name": "customer_code"
      },
      "target": {
        "class_name": "Customer",
        "attribute_name": "customerCode"
      },
      "semantic_mapping": {
        "mapping_type": "direct"
      }
    }
  ],
  "modeling_report": {
    "report_type": "full_modeling",
    "summary": "客户与订单是核心业务对象，客户类型等码表内嵌为属性枚举。",
    "object_decisions": [
      {"source_table": "crm_customer", "decision": "core_object", "reason": "客户具备稳定身份、生命周期和问数落点。"},
      {"source_table": "crm_order", "decision": "event_or_fact_object", "reason": "订单承载交易履约事实，可作为关系端点。"},
      {"source_table": "crm_customer_type", "decision": "enum_dictionary_merge", "reason": "客户类型是低基数字典，优先并入客户类型枚举属性。"}
    ]
  }
}
```
