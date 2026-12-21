# Saving and publishing MetricViews outside generation sessions

Use this skill's script `node <this-skill>/scripts/capability.mjs metric-view <command>` (also supports `function list|get|save|delete` for standalone functions):

1. **Test and save**: `metric-view generate --save @metric.json` first runs the package on live data with each parameter's `value`, and only when every run passes saves it as a draft and prints the definition with its `id`; without `--save` it only tests. To change a saved metric, keep its `id` and `function.id` in the definition (without `id` a second metric is created), then publish it again after saving.
2. **Publish**: `metric-view publish <id> [--access <audience>]`. First publication defaults to `self` (only the author); the user may also choose `domain` (everyone in the domain), or `policy:<policyId>` when the caller has `authorization.policies.change` (selecting a specific policy without permission is rejected at the boundary). Later publications keep existing grants and omit `--access`.
3. **Verify**: `metric-view execute <id> '{"customer_id":"C001"}'`.

Definition rules:

- At the top level write `name`, `description`, and `function`. Do not write `status`, `publicationAccess`, or `sourceObjectTypes`: `publish` decides status and audience, and the platform derives source object types from the code explanation.
- `function.operation` is always `OPERATION_READ`; write `function.files` as described in [Authoring function packages](../SKILL.md#authoring-function-packages), with paths lacking the `outputs/` prefix; each `function.parameters` item has `name`, `type`, `description`, and `value` (the test value).
- **Column labels go in `function.returnDef.columnLabels`**: `{outputKey: label}`, with exactly the function's output column keys, no more and no fewer. Write a user-language label for every output column (using the ontology display name for columns taken directly from an attribute); saving and publishing preserve these labels and sync them into `returnDef.sourceAnalysis`, which panels read directly without defining separate header messages. When omitted, headers fall back to the keys.

## Querying Interfaces

A MetricView declares and binds no Interface read method. To query an Interface, put its name directly in the object node's `class` inside the package DSL. A parameterless pure DSL MetricView may still be submitted as one `.json` file; for inputs or post-processing, call `query_runtime.query(dsl)` from Python.

- The Interface node expands over same-source implementing classes; filters, grouping, sorting, pagination, and graph traversal follow the DSL specification in `ontoplato-query`. Cross-source implementations are not allowed, and unsupported adapters reject save or execution.
- Project only declared Interface attributes plus identity fields `__ontomato_interface`, `__ontomato_class`, and `__ontomato_key`; concrete-class-specific attributes are not directly available on an Interface node. Object identity is concrete class + concrete key, so project and sort by `__ontomato_class` and `__ontomato_key` when distinguishing objects or paginating stably.
- `columnLabels` must match every actual output key one-to-one, including any selected identity fields. The platform applies permissions independently to each implementation branch.
- MetricViews are read Functions: they cannot call `callInterface` and cannot use an Interface as a write target. Interface Action dispatch belongs to the write-side Action runtime.

Example (a parameterized Python MetricView querying the `Facility` Interface while preserving concrete identity):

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

Complete example (one parameter; replace class and field names with the real names returned by `schema`):

```json
{
  "name": "Customer order summary",
  "description": "Order count and total order amount of one customer.",
  "function": {
    "name": "customer_order_summary",
    "operation": "OPERATION_READ",
    "parameters": [{"name": "customer_id", "type": "TYPE_STRING", "description": "Customer ID", "value": "C001"}],
    "files": [
      {
        "path": "main.py",
        "content": "# ontomato-python:2\nimport json\nfrom query_runtime import query, parameters\n\norder = {\"idx\": 0, \"variable\": \"o\", \"class\": \"sales_order\", \"conditions\": {\"properties\": {\"operator\": \"logic\", \"and\": [\n    {\"field\": \"customer_id\", \"operator\": \"=\", \"value\": parameters[\"customer_id\"]}]}}}\nfields = [{\"variable\": \"o\", \"field\": \"id\", \"function\": \"count\", \"as\": \"order_count\"},\n          {\"variable\": \"o\", \"field\": \"amount\", \"function\": \"sum\", \"as\": \"total_amount\"}]\ndsl = {\"problem\": \"Order count and amount of one customer\", \"answer\": {\"steps\": [\n    {\"graph\": {\"patterns\": [{\"objects\": [order]}], \"pattern_logic\": \"and\"}, \"output\": {\"to_user\": True, \"fields\": fields}}]}}\nprint(json.dumps({\"answer\": query(dsl)}, ensure_ascii=False))\n"
      }
    ],
    "returnDef": {"columnLabels": {"order_count": "Orders", "total_amount": "Total order amount"}}
  }
}
```
