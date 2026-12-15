# 审计自动生成的属性与字段映射

只读审计：列出**确定性层自动生成**的属性（关系 join 键的承载属性）与字段映射
（`source_lineage_type=attribute_source_field_refs`），并把可疑的来源绑定挑出来。

## 为什么需要它

平台在对象/属性/关系写入后会自动补承载属性并物化 direct 映射。当来源绑定本身是错的
（把**另一个对象的身份键列**挂到本对象、或 `(数据源, 表)` 组合根本不存在）时，自动映射会把
错误放大成一批"看起来正常的直连映射"，而治理待办只会说"关系缺承载属性"或"属性没完成映射"，
看不出"这是自动生成的、而且生错了"。这个工具把这块事实补齐。

## 发现的问题码

| code | 级别 | 含义 |
|---|---|---|
| `attribute_source_table_not_found` | error | 属性声明的 `(数据源, 表)` 组合在项目 Schema 里不存在（表存在但不在该数据源下） |
| `attribute_source_is_other_object_identity` | error | 属性把**另一个对象的身份键列**当自己的来源，且本对象没声明该表 |
| `attribute_source_outside_object_tables` | warning | 来源表不属于本对象声明的来源表（可能是多表合并没声明，也可能是挂错对象） |
| `auto_mapping_source_unresolvable` | error | 自动生成的映射，来源在项目 Schema 里解析不到（表或字段不存在） |
| `auto_mapping_cross_object_identity` | error | 自动生成的映射把另一个对象的身份键列写进了本对象 |
| `ignored_source_has_active_mapping` | error | 同一源字段同时存在 `ignored` 与 active 映射（决策对撞） |
| `relationship_carrier_missing` | error | 关系 join 键在端点对象上没有承载属性（与治理门禁同一实现） |

## 使用方式

- 每轮本体写入之后、或在治理待办里看到「关系缺承载属性 / 属性没完成映射」时调用一次；
- 按 `entity_keys` 缩小范围（例如只审计刚写过的对象）；
- 拿到 `findings` 后按每条 `recommended_action` 修：
  - 跨对象身份键 → 删掉挂错的承载属性（`repair_auto_generated_artifacts` 的 `discard_attribute`），改动由关系承载；
  - 来源表/字段解析不到 → 修正属性来源（`repair_auto_generated_artifacts` 的 `rebind_attribute_source`）；
  - 想忽略某源字段 → 用 `save_ontology_field_mappings` 写 `ignored_fields`（带理由）。
- 修复动作写入后平台会自动重编译规则并跑定向样例试跑；样例试跑未过时用
  `apply_mapping_operations`（`op=dry_run`，可传 `mapping_definition_ids`）重试。

## 边界

- 只读：不写任何业务状态；`mutates_business_state=false`。
- 「项目还没有任何 Schema」是未知状态，不会当成错误报出（与写入侧门禁同口径）。
