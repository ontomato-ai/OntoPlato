# 生成会话之外保存与发布 MetricView

使用本技能脚本 `node <this-skill>/scripts/capability.mjs metric-view <command>`（也支持 `function list|get|save|delete` 管理独立函数）：

1. **试跑并保存**：`metric-view generate --save @metric.json` 先用各参数的 `value` 在实时数据上运行函数包，全部通过后保存为草稿，输出带 `id` 的定义；不带 `--save` 只试跑。修改已保存的指标时，在定义里保留其 `id` 与 `function.id`（不带 `id` 会另建一个指标），保存后须重新发布。
2. **发布**：`metric-view publish <id> [--access <受众>]`。首次发布默认 `self`（仅自己）；也可由用户选择 `domain`（本域全员），或在具备「权限与策略管理·更改」权限时选择 `policy:<policyId>`（仅授给该权限策略，无权选择指定策略时服务端直接拒绝）。之后再发布沿用已有授权，不带 `--access`。
3. **验证**：`metric-view execute <id> '{"customer_id":"C001"}'`。

定义写法：

- 顶层写 `name`、`description` 与 `function`。不写 `status`、`publicationAccess`、`sourceObjectTypes`：状态与受众由 `publish` 决定，来源对象类由平台从代码解释推出。
- `function.operation` 固定为 `OPERATION_READ`；`function.files` 按[编写函数包](../SKILL.md#编写函数包)编写，路径不带 `outputs/` 前缀；`function.parameters` 每项写 `name`、`type`、`description` 与 `value`（`value` 为试跑取值）。
- **列名写在 `function.returnDef.columnLabels`**：`{输出键: 列名}`，键与函数输出的列键完全一致、不多不少；每个输出列写用户语言的列名（直接取自本体属性的列用本体显示名），保存与发布时保留并同步到 `returnDef.sourceAnalysis`，面板直接取用而不再另配表头词条；省略时回退显示键名。

## 查询 Interface

MetricView 不声明、不绑定 Interface 的读方法。需要按 Interface 查询时，直接在函数包的 DSL 中把对象 `class` 写为 Interface 名；无参纯 DSL 仍可直接提交单个 `.json` 文件，带参或需二次计算时在 Python 中调用 `query_runtime.query(dsl)`。

- Interface 节点按其同源实现类展开，过滤、分组、排序、分页和图查询遵循 `ontoplato-query` 的 DSL 规范；不可跨数据源，当前不支持的适配器会在保存或执行时拒绝。
- 投影只能使用 Interface 声明属性及身份字段 `__ontomato_interface`、`__ontomato_class`、`__ontomato_key`，不能直接投影某个具体实现类独有的属性。对象身份由 `__ontomato_class + __ontomato_key` 唯一确定，需要区分具体对象或稳定排序分页时显式投影并排序。
- `columnLabels` 必须与实际输出键一一对应，包括选择输出的身份字段。权限由平台按各实现类分支独立应用。
- MetricView 是读函数，不能调用 `callInterface`，也不能把 Interface 当作写目标；接口动作分派属于 Action 写侧。

示例（在带参 Python MetricView 中查询 `Facility` Interface，并保留具体实现身份）：

```python
# ontomato-python:2
import json
from query_runtime import parameters, query

facility = {
    "idx": 0,
    "variable": "facility",
    "class": "Facility",
    "conditions": {
        "properties": {
            "operator": "logic",
            "and": [{"field": "code", "operator": "like", "value": parameters["code"]}],
        }
    },
}
dsl = {
    "problem": "Facilities matching code",
    "answer": {
        "steps": [{
            "graph": {"patterns": [{"objects": [facility]}], "pattern_logic": "and"},
            "output": {
                "to_user": True,
                "fields": [
                    {"variable": "facility", "field": "__ontomato_interface", "as": "interface_name"},
                    {"variable": "facility", "field": "__ontomato_class", "as": "class_name"},
                    {"variable": "facility", "field": "__ontomato_key", "as": "class_key"},
                    {"variable": "facility", "field": "name", "as": "facility_name"},
                ],
                "sort": {"fields": [
                    {"variable": "facility", "field": "__ontomato_class", "order": "asc"},
                    {"variable": "facility", "field": "__ontomato_key", "order": "asc"},
                ]},
                "limit": {"count": 100, "offset": 0},
            },
        }],
    },
}
print(json.dumps({"answer": query(dsl)}, ensure_ascii=False))
```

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
