# 修复自动生成的属性/映射与被下线的来源绑定

修正**确定性层自动生成但不对**的产物，或把被编译前来源修复误下线的映射恢复为有效映射。
可先 `op=preview` 看将要发生什么，再 `op=apply` 执行。

> 写入类工具：`operation_type=write`、`safety=mutating`、`risk_level=medium`。
> `preview` 只读；`apply` 会写本体并触发写入后收尾（确定性补全 → 编译 → 定向样例试跑）。

## 什么时候用

- 先用 `audit_auto_generated_artifacts` 拿到 findings，再按 `recommended_action` 在这里修：
  - `attribute_source_is_other_object_identity` / `auto_mapping_cross_object_identity`：
    对端对象的身份键被挂成了本对象的属性 → `discard_attribute`；
  - `attribute_source_table_not_found` / `attribute_source_outside_object_tables`：
    属性来源挂错表 → `rebind_attribute_source`。
- `get_ontology_state(scope='summary')` 的 `mapping_source_repairs` 里出现
  `action=retired` 的映射时，用 `scope=retired_source_bindings` 批量重新解析。

## 两种 scope（修什么）

| scope | 用途 | 必填 |
|---|---|---|
| `items`（默认） | 按 `items[]` 逐条修自动生成的属性/来源绑定 | `items` |
| `retired_source_bindings` | 批量重新解析 `source_repair.action=retired` 的映射 | 无（可用 `source_repair_reason`/`limit` 收窄） |

## 参数语义

| 参数 | 作用域 | 语义 |
|---|---|---|
| `op` | 总是 | `preview` 只回报；`apply` 写库并收尾。 |
| `scope` | 总是 | 选择修复对象；缺省 `items`。 |
| `items[]` | 仅 `scope=items` | 逐条修复项；每项自带 `op`（`discard_attribute`/`rebind_attribute_source`）和 `reason`（本次修复的审计理由）。 |
| `source_repair_reason` | 仅 `scope=retired_source_bindings` | 只修复该 `source_repair.reason`（如 `ambiguous_in_other_tables`）；缺省=全部 retired。**不是** `items[].reason`。 |
| `limit` | 仅 `scope=retired_source_bindings` | 单次最多处理条数，默认 100，上限 200。 |

## `scope=items` 的操作

| op | 必填 | 说明 |
|---|---|---|
| `discard_attribute` | `entity_key`,`attr_key`,`reason` | 删除该属性及其**自动生成**的字段映射。属性含人工/AI 显式写的映射时拒绝（请改用 `apply_ontology_operations(op=delete_attribute)` 或先处理映射）。身份属性/被关系引用的必需属性不会被删。 |
| `rebind_attribute_source` | `entity_key`,`attr_key`,`datasource_id`,`table_name`,`field_name`,`reason` | 用新的来源**替换**该属性的来源声明（不是合并）；新来源必须通过「来源属于该对象」门禁。 |

## `scope=retired_source_bindings` 的用法

1. `op=preview`：逐条返回 `resolution`（`ok`/`rebound`/`retired`/`unknown`）、
   `reason`、`resolved_table_name`/`resolved_field_name`；
2. 确认后 `op=apply`：写回来源、清 `source_repair`、同步属性 `mapping_status`，并触发编译；
3. 仍解析不到唯一来源的映射保持原状，返回 `ok=false`，不会猜错误来源。

**不要**用新 `mapping_key` 另建重复映射，也不要手工猜 `excel:HVDC!R1C2` 物理键。

## 边界与收尾

- `scope=items` 一次最多 50 条；每条独立执行，单条失败不影响其它条。
- `preview` 不写任何东西，只回报每条会做什么（含拒绝原因）。`applied_count`/`ok` 表示“可执行/可恢复”，不是已经写库。
- 写入后平台自动收尾：确定性补全 → 重新编译缺失的映射规则 → 对新增中高风险规则跑定向样例试跑。
  返回值里的 `deterministic_completion.compile.validation` 就是这次收尾的事实。
- **不做**已有工具覆盖的事：重跑/重试样例试跑用 `apply_mapping_operations(op=dry_run)`；
  忽略源字段用 `save_ontology_field_mappings(ignored_fields=...)`；改映射类型用
  `save_ontology_field_mappings(field_mappings=...)`。
