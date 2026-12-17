# 生成会话之外保存与发布 MetricView

使用本技能脚本 `node <this-skill>/scripts/capability.mjs metric-view <command>`（也支持 `function list|get|save|delete` 管理独立函数）：

1. **试跑并保存**：`metric-view generate --save @metric.json` 先用各参数的 `value` 在实时数据上运行函数包，全部通过后保存为草稿，输出带 `id` 的定义；不带 `--save` 只试跑。修改已保存的指标时，在定义里保留其 `id` 与 `function.id`（不带 `id` 会另建一个指标），保存后须重新发布。
2. **发布**：`metric-view publish <id> [--access <受众>]`。首次发布默认 `self`（仅自己）；也可由用户选择 `domain`（本域全员），或在具备「权限与策略管理·更改」权限时选择 `policy:<policyId>`（仅授给该权限策略，无权选择指定策略时服务端直接拒绝）。之后再发布沿用已有授权，不带 `--access`。
3. **验证**：`metric-view execute <id> '{"customer_id":"C001"}'`。

定义写法：

- 顶层写 `name`、`description` 与 `function`。不写 `status`、`publicationAccess`、`sourceObjectTypes`：状态与受众由 `publish` 决定，来源对象类由平台从代码解释推出。
- `function.operation` 固定为 `OPERATION_READ`；`function.files` 按[编写函数包](../SKILL.md#编写函数包)编写，路径不带 `outputs/` 前缀；`function.parameters` 每项写 `name`、`type`、`description` 与 `value`（`value` 为试跑取值）。
- **列名写在 `function.returnDef.columnLabels`**：`{输出键: 列名}`，键与函数输出的列键完全一致、不多不少；每个输出列写用户语言的列名（直接取自本体属性的列用本体显示名），保存与发布时保留并同步到 `returnDef.sourceAnalysis`，面板直接取用而不再另配表头词条；省略时回退显示键名。

完整样例（一个参数；类名与字段名换成 `schema` 返回的真实名称）：

```json
{
  "name": "客户订单汇总",
  "description": "指定客户的订单数与订单金额合计。",
  "function": {
    "name": "customer_order_summary",
    "operation": "OPERATION_READ",
    "parameters": [{"name": "customer_id", "type": "TYPE_STRING", "description": "客户编号", "value": "C001"}],
    "files": [
      {
        "path": "main.py",
        "content": "# ontomato-python:2\nimport json\nfrom query_runtime import query, parameters\n\norder = {\"idx\": 0, \"variable\": \"o\", \"class\": \"sales_order\", \"conditions\": {\"properties\": {\"operator\": \"logic\", \"and\": [\n    {\"field\": \"customer_id\", \"operator\": \"=\", \"value\": parameters[\"customer_id\"]}]}}}\nfields = [{\"variable\": \"o\", \"field\": \"id\", \"function\": \"count\", \"as\": \"order_count\"},\n          {\"variable\": \"o\", \"field\": \"amount\", \"function\": \"sum\", \"as\": \"total_amount\"}]\ndsl = {\"problem\": \"某客户的订单数与订单金额\", \"answer\": {\"steps\": [\n    {\"graph\": {\"patterns\": [{\"objects\": [order]}], \"pattern_logic\": \"and\"}, \"output\": {\"to_user\": True, \"fields\": fields}}]}}\nprint(json.dumps({\"answer\": query(dsl)}, ensure_ascii=False))\n"
      }
    ],
    "returnDef": {"columnLabels": {"order_count": "订单数", "total_amount": "订单金额合计"}}
  }
}
```
