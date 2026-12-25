---
name: ontoplato-query
description: 查数前摸清有哪些业务对象、字段、关联和可选取值，查业务口径说明与现成指标，并编写和执行只读查询核对数据。用自然语言问数、找原因用 ontoplato-analyst，交付可追溯的正式结果表用 ontoplato-data-retrieval。
compatibility: 需要 Node.js 24+ 及已授权的 OntoPlato 本体服务凭据。
---

# 本体查询

查询类、字段、关系或术语时，只查缺少的结构或业务知识。写查询时以本页 DSL 为准，复用已有的准确类名和字段。自然语言问数由 `ontoplato-analyst` 组织，正式交付查询数据集用 `ontoplato-data-retrieval`。

**区分可查询范围和模型定义。** `classes` 只列出当前身份与会话可查的类。`schema` 找不到某个类时，说明“当前查询范围内未找到”，不能据此断言域内没有这个类、没有业务记录或某个角色缺权限。若用户关心的是模型是否已建，在有管理读取权限时用 `ontoplato-model-builder` 核对定义。管理目录中可见也不代表能读取业务行。

从工作区根目录执行 `node <this-skill>/scripts/ontomato.mjs <command>`。`<this-skill>` 指本 `SKILL.md` 所在目录，`@file` 相对于工作区根目录。

## 对用户说明与卡点

向用户说明时用业务名称（对象和字段的显示名、口径说明）讲清查了哪些业务数据、按什么条件和口径、结果是什么；不提 DSL、类与字段的技术名、`__ontomato_*` 身份字段、Interface 等内部名称和编号，用户明确问技术细节时再给。

办不成时先交代已查到的内容，再按报错中的 HTTP 状态、`code`、`message`、`params` 分流，不猜原因，也不把 `detail`、HTML 或堆栈原样转给用户：

- **数据为空或缺模型**：查询成功但没有行，说明在当前可查范围和条件下没有记录；找不到所需对象、字段或关联，说明当前可查的业务模型缺这一项。是否真没建按上文用 `ontoplato-model-builder` 核对；能建模的用户可接着补模型，否则请其联系本域数据建模负责人。
- **权限不足（403）**：按结构化 403 报出缺失的权限名称，并按 `ontoplato-permission`「看懂被拒并指路」区分找对象作者还是本域管理员。
- **一次性故障或用法错误**：5xx、超时、网关错误、凭据过期、参数错误时，如实说明本次没拿到结果，修正参数或稍后重试，不要说成平台不支持。确认当前版本确实不具备所需能力（核对本页与 `ontoplato-product-guide`）后，才用 `ontoplato-feedback` 按本轮情况草拟反馈，经用户确认后提交。

## 连接方式

脚本按以下顺序自动适配运行环境，无需区分两套命令：

1. **平台托管运行**：宿主自动注入 `ONTOMATO_EXECUTION_CALLBACK`（请求头 `X-Ontomato-Callback-Credential`）及运行上下文；执行 `run-metric` 时自动走宿主注入的 `ONTOMATO_RETRIEVAL_CALLBACK_URL`。
2. **外部环境变量**：配置 `ONTOMATO_ONTOLOGY_URL`（含本体网关前缀，或由 `ONTOMATO_URL` 推导为 `<ONTOMATO_URL>/api/data-query`），以及 `ONTOMATO_API_KEY`（请求头 `X-API-Key`）或 `ONTOMATO_TK`（请求头 `tk`）。
3. **配置文件回退**：上述环境变量缺省时，依次回退读取当前工作目录或本技能目录下的 `application.yml`（支持 `ontologyUrl`、`envUrl`、`apiKey`、`tk` 或 `user`/`password`/`domainId` 自动 RSA SSO 登录）。

设置 `ONTOMATO_LANGUAGE`、`ONTOMATO_CORRELATION_ID` 时会自动透传；执行 `run-metric` 时支持通过 `ONTOMATO_OUTPUT_DIR` 指定输出根目录（默认 `outputs`）。

## 命令一览

| 命令 | 接口与输出 |
| --- | --- |
| `dataset-desc` | `GET /ontology/query/overview`；输出本体数据集总览说明 |
| `classes` | `GET /ontology/query/overview`；输出可见对象类名与说明 |
| `schema <class>...` | `POST /ontology/query/schema`；输出指定类的已启用字段与直接关系（省略空字段） |
| `relationships <class>...` | `POST /ontology/query/schema`；仅输出指定类的直接关系 |
| `distinct-values <class> <attribute> [--like text] [--limit n]` | `POST /ontology/query/distinct-values`；输出字段枚举值与完整性标记（`--limit` 默认 100） |
| `execute-dsl <json\|@file>` | `POST /ontology/query/execute-dsl`；执行单条本体 DSL 并输出数据行与执行元信息 |
| `knowledge <question> [--limit n]` | `POST /ontology/query/knowledge/search`；检索匹配的业务知识条目（`--limit` 默认 10） |
| `metrics <question> [--cursor id] [--limit n]` | `POST /ontology/query/metrics/search`；检索已发布指标视图、版本号与分页游标（`--limit` 默认 10） |
| `execute-metric <id> --revision <revision> [<json\|@file>] [--binding id]` | `POST /ontology/query/metrics/execute`；直接执行指定版本指标并打印结果 JSON |
| `recall-metrics <question>` | `POST /ontology/query/metrics/recall`；按自然语言问题召回候选已发布指标，超过 3 秒超时报错（`RECALL_TIMEOUT`） |
| `run-metric <id> --revision <revision> --question <question> [--binding id \| --params <json\|@file>]` | 发起正式指标取数运行，等待完成后将原始结果写入 `outputs/metrics/<key>.dataset.json`，并输出 `{path,title,rowCount,columns,truncation,receiptId}` |

参数与输出约定：

- `--binding` 指定指标已有预设参数组；`--params` 传入参数 JSON 对象，两者互斥（修改任一参数时通过 `--params` 传入完整参数对象）。
- `execute-metric` 直接返回查询 JSON，适合快速查看；需要可溯源、带回执的正式数据集文件（`.dataset.json`）时使用 `run-metric`。
- 命令成功时将结果打印到 stdout 且退出码为 0；失败时仅在 stderr 打印服务端原始错误信息（例如 `limit must be between 1 and 100`）、stdout 为空且退出码为 1。
- 下游脚本应先检查退出码，成功后再解析 stdout；严禁将 stderr 合并到待解析文件（禁止 `2>&1`），以免把错误文本当作 JSON 解析而掩盖真实报错。
- 解析 JSON 请使用 `node` 或 `python3`（运行环境未安装 `jq`）。

**字段可见性**。只有能读取某个属性时，才能区分记录有值或为空。查询结构未提供该属性且没有可用的等价来源时，对应分组、空值人数和填写率均无法统计。

## 本体 DSL 规范

提交给 `execute-dsl` 的请求体为单个 JSON 对象，包含 `problem`（问题描述）和 `answer.steps`（有序查询步骤数组；单步查询也必须放在 `steps` 数组中）。具体类名、字段名、字段类型和具体关系名均以 `schema` 返回为准；Interface 关系契约名以 Interface 定义或模型结构为准。按声明原样填写，不要添加前导斜杠。

### Interface 查询

- 对象节点 `class` 既可写具体类名，也可写当前查询范围内可见的 Interface 名。Interface 不能实例化为物理对象；写 Interface 名表示查询其所有当前可见实现类的对象集合。
- 平台按 Interface 定义和 `interfaceImplementations` 把 Interface 节点等价展开为各实现类在同源数据源上的 `UNION ALL`。过滤使用 Interface 声明属性（通过各实现类的属性映射落到具体字段）；分组、HAVING、排序、分页和图连接在同一数据源内对展开结果执行，不需要产品级统一物化层。数据源本身不启用 Interface 读时，保存或查询会明确拒绝。
- Interface 关系边的 `type` 写 Interface 契约声明的 `relationships[].name`（如果边指向 Interface，则写该 Interface 上的契约名），由每个实现类的关系映射展开为具体类关系。契约的 `direction`（`outgoing` / `incoming`）只描述 Interface 在具体关系中的方向，不改变 DSL 写法：DSL 用 `from`/`to` 指定本次要连接的两端，平台按契约方向和具体关系的真实 `fromclass`/`toclass` 连接。Interface 与具体类可以出现在同一模式中：边连接 Interface 契约和具体类目标，或连接两个 Interface；具体关系名只用于具体类之间的边。
- Interface 的实现类必须同源，Interface 关系及其映射的具体关系也不可跨源。当前内置适配器中支持 Interface 读的有 PostgreSQL、MySQL、SQL Server、ClickHouse、GaussDB、DuckDB、MongoDB、Neo4j、ArangoDB、TDengine；M3、Elasticsearch、OpenSearch 不支持。
- 行级和列级权限按实现类分支分别应用，再把可见结果合并。某实现类不可见或被过滤时，不会因为它实现了同一个 Interface 而绕过权限。
- Interface 查询结果中，`__ontomato_interface` 是 Interface 名，`__ontomato_class` 是实际实现类名，`__ontomato_key` 是该实现类的主键值。Interface 名不是对象主键；唯一对象身份始终是“具体类名 + 具体主键”。当结果需要区分具体对象或稳定排序、分页时，显式投影这三个身份字段，并优先把 `__ontomato_class`、`__ontomato_key` 加入排序键：

```json
{
  "problem": "Facilities with alerts",
  "answer": {
    "steps": [
      {
        "graph": {
          "patterns": [
            {
              "objects": [
                {
                  "idx": 0,
                  "variable": "facility",
                  "class": "Facility",
                  "conditions": {
                    "properties": {
                      "operator": "logic",
                      "and": [{"field": "code", "operator": "like", "value": "PVG"}]
                    }
                  }
                },
                {"idx": 1, "variable": "alert", "class": "Alert"}
              ],
              "relationship": [
                {"from": 0, "to": 1, "type": ["facility_has_alert"], "min_hops": 1, "max_hops": 1}
              ]
            }
          ],
          "pattern_logic": "and"
        },
        "output": {
          "to_user": true,
          "fields": [
            {"variable": "facility", "field": "__ontomato_interface", "as": "interface_name"},
            {"variable": "facility", "field": "__ontomato_class", "as": "class_name"},
            {"variable": "facility", "field": "__ontomato_key", "as": "class_key"},
            {"variable": "facility", "field": "name", "as": "facility_name"},
            {"variable": "alert", "field": "id", "as": "alert_id"}
          ],
          "sort": {
            "fields": [
              {"variable": "facility", "field": "__ontomato_class", "order": "asc"},
              {"variable": "facility", "field": "__ontomato_key", "order": "asc"}
            ]
          },
          "limit": {"count": 20, "offset": 0}
        }
      }
    ]
  }
}
```

- `classes` 可能列出当前可见的 Interface；`schema <Interface>` 返回其可见字段（包括上述身份字段）。完整 Interface 关系契约和实现类映射属于模型定义，有管理读取权限时用 `ontoplato-model-builder` 查看。
- DSL 只支持读取 Interface；不能把 Interface 当作 `insert`/`update`/`delete` 的物理写目标。经由 Interface 写 Action 使用 `ontoplato-capability-builder` 的 `callInterface`，不属于 DSL。

### 图模式与过滤条件

- 每一步包含 `graph` 和 `output`。`graph.patterns` 为图模式列表，`graph.pattern_logic`（`and` 或 `or`）用于组合多个模式。
- 每个模式包含 `objects`。每个对象需有模式内唯一整数 `idx`、供字段引用的 `variable`、类名 `class` 以及可选 `conditions`。
- 关系 `relationship` 与所属对象放在同一模式内。每条边通过 `from` 和 `to` 指向关系声明的源对象与目标对象 `idx`。请从 `schema` 读取 `fromclass`/`fromField` 与 `toclass`/`toField`：边将 `from` 对象的 `fromField` 连接到 `to` 对象的 `toField`（自关联如 `id` → `parent_id` 时，父节点为 `from`、子节点为 `to`）。`type` 填写已声明关系名数组（`["*"]` 表示全部），`min_hops: 1`，关系型外键列 `max_hops: 1`；支持多跳遍历的数据源中 `-1` 表示不限跳数。多对象模式中边必须连通全部对象；单对象可省略 `relationship`；无关联对象请分开查询。
- 对象的 `conditions` 可包含 `properties`、`text`、`vector`、`timeseries`，不同类型条件之间按 AND 组合，省略的类型不加约束。
- 属性条件包含 `field`、`operator`、`value`，值类型须与字段声明一致。支持操作符：`=`、`!=`、`>`、`>=`、`<`、`<=`、`between`（两值数组）、`like`、`not like`、`in`（数组）、`is` 与 `is not`（搭配 JSON `null`）。列表排除请用 `not` 包裹 `in`。复合逻辑使用 `operator: "logic"` 及 `and`、`or`、`not` 数组（`not` 中只放 1 条子条件；否定多条时在内部套单个 `and`/`or`）。文本按字典序比较（`'100' < '45'`）；以文本存储的数字如需数值比较或 `avg`/`sum`，请按 `ontoplato-data-retrieval` 改用 Python 逻辑包转换。`null` 不匹配 `=`、`!=`、`like`、`not like`、`in`（即使在 `not` 下）；需保留空值行时用 `or` 显式加 `is null`。
- 全文条件 `text` 接受 `fields`（字段数组）、`query`、`operator`（`match`、`phrase` 或 `fuzzy`）和 `boost`（权重）。在关系型数据库数据源上，`text` 语义为对指定（或调用人有权查看的全部启用 `varchar`/`text`）字段做子串匹配（等价于这些字段上的 `like` 逻辑或），仅支持 `operator: "match"`（或省略）与默认 `boost: 1.0`（或省略），不做相关性排序；传入 `phrase`、`fuzzy`、非 `1.0` 的 `boost`，或目标类没有可搜索的已授权 `varchar`/`text` 字段时会直接报错，不会静默忽略。
- 向量条件 `vector.properties` 使用 `operator: "logic"` 与 `and`/`or` 数组；每项指定向量字段 `field`、文本 `query` 与可选 `topK`（1–50，默认 20）。它在全类范围查找最接近 `query` 的 `topK` 份文件并保留其所属对象（同一对象拥有多份命中文件只计一次，返回对象数可能少于 `topK`）。向量检索无相关性阈值也不返回分值，即使没有直接相关文件仍会返回最近邻。
- 时序条件 `timeseries.properties` 使用 `operator: "logic"` 与 `and`/`or` 数组；每项指定桶字段 `field`、`time_range`、`conditions` 与非空 `asserts` 数组。`time_range` 的 `start`/`end` 格式为 `yyyy-MM-dd HH:mm:ss`（`end` 为空表示当前时间）。指标条件按 AND 组合，每项含 `metric`、`operator`、`value`（`name` 支持 `=`/`like` 配字符串或 `in` 配字符串数组；`value` 支持 `=`/`>`/`>=`/`<`/`<=` 配数值）。每条断言含 `function`（`avg`/`sum`/`max`/`min`）、`interval`（正整数加 `m`/`h`/`d`/`w`/`M`/`y`）、数值比较 `operator` 与 `value`，多条断言按 AND 作用于过滤后的时序。

### 输出、聚合与临时表

- `output.fields` 为投影列表，常规投影指定 `variable`、`field`、`as`（输出别名）。`to_user: true` 表示返回该步结果。
- **只有单对象且无关系的步骤才能做聚合、分组或去重。** 包含两个及以上对象的步骤严禁使用 `function`、`distinct` 或 `group_by`（哪怕只做总数统计或快查）：必须先在第一步连接并投影明细列，设 `to_user: false` 与 `save_table`，再在下一步从该临时表计算。仅需返回连接明细而不做计算时可单步返回。临时表名以字母开头（如 `temp01`），后续步骤以该 `save_table` 名作为 `class`、以投影的 `as` 名作为字段名。临时表仅在本次 DSL 执行期间存活，对象过滤条件应写在保存临时表的步骤中。
- 已确认的一对多外键连接后，不要从连接明细临时表对“一”端投影字段求和、平均或计数：每个源值会按匹配的“多”端记录重复。应先按源粒度聚合，或先按“一”端主键分组再计算。服务端会在关系和主键元数据足以证明该基数时执行此检查。
- 聚合使用 `function`：`count`、`sum`、`avg`、`min`、`max`；`distinct: true` 用于输出或聚合输入去重。`group_by.fields` 列出分组键的 `variable` 与 `field`；投影、算术表达式或排序中所有非聚合输入字段均须出现在分组键中。`group_by.having` 使用 `variable`、`field`、`function`、可选 `distinct`、`operator`（`=`/`!=`/`>`/`>=`/`<`/`<=`）与 `value` 过滤分组。
- 数值算术运算需读取临时表，在投影中只写 `expr` 与 `as`（支持字段引用、数字、括号与 `+` `-` `*` `/`）；聚合放在 `function` 字段中。算术、分组和排序均按字段声明类型执行。
- 返回向量字段或时序桶字段时，须先投影到临时表。向量字段在后续投影中可带 `query` 与可选 `topK` 返回匹配文件：按与向量条件相同的方式查找文件，仅保留拥有命中文件的对象行，并按相似度从近到远列出每行命中的文件；不带 `query` 时返回全部文件。每个返回文件项含 `path`、`text`，保存了原始文件名时还含可选 `name`；带 `query` 且未显式指定排序时默认按相似度排序。时序桶投影可带 `time_range`、指标 `conditions` 及可选 `function`/`interval` 做桶内聚合，输出时间戳、指标名、数值与标签。向量与时序桶字段不可用作分组键、HAVING 或排序键。
- `sort.fields` 列出 `variable`、`field`、`order`（`asc` 或 `desc`）；按计算结果排序时直接写输出别名并省略 `variable`。`limit` 含 `count` 和 `offset`，仅放在最终步骤（可与排序、分组同步骤）。省略 `limit` 时默认上限为 20,000 行；需要完整结果请显式分页或聚合。

数据源适配器会拒绝其不支持的语法结构。请参照下方完整示例并替换为实际 `schema` 中的类名、字段名和关系名。

### 完整示例

```json
{
  "problem": "Summarize matching records by category and bounds",
  "answer": {
    "steps": [
      {
        "graph": {
          "patterns": [
            {
              "objects": [
                {
                  "idx": 0,
                  "variable": "record",
                  "class": "record",
                  "conditions": {
                    "properties": {
                      "operator": "logic",
                      "and": [
                        {"field": "status", "operator": "=", "value": "active"},
                        {"field": "reading", "operator": "between", "value": [20, 30]},
                        {"field": "length", "operator": ">", "value": 10},
                        {"field": "name", "operator": "in", "value": ["Example A", "Example B"]},
                        {"field": "label", "operator": "like", "value": "sample"},
                        {"field": "owner", "operator": "is not", "value": null},
                        {"field": "upper_bound", "operator": ">", "value": 0}
                      ]
                    },
                    "text": {"fields": ["description"], "query": "example terms", "operator": "match", "boost": 1.0},
                    "vector": {
                      "properties": {
                        "operator": "logic",
                        "and": [{"field": "feature_vector", "query": "example terms", "topK": 10}]
                      }
                    },
                    "timeseries": {
                      "properties": {
                        "operator": "logic",
                        "and": [
                          {
                            "field": "metrics",
                            "time_range": {"start": "2024-01-01 00:00:00", "end": "2024-01-31 23:59:59"},
                            "conditions": [
                              {"metric": "name", "operator": "=", "value": "example_metric"},
                              {"metric": "value", "operator": ">", "value": 80}
                            ],
                            "asserts": [
                              {"function": "avg", "interval": "1h", "operator": ">", "value": 80},
                              {"function": "max", "interval": "1m", "operator": "<", "value": 80}
                            ]
                          }
                        ]
                      }
                    }
                  }
                },
                {"idx": 1, "variable": "collection", "class": "collection"}
              ],
              "relationship": [{"from": 0, "to": 1, "type": ["record_collection"], "min_hops": 1, "max_hops": 1}]
            }
          ],
          "pattern_logic": "and"
        },
        "output": {
          "to_user": false,
          "save_table": "temp01",
          "fields": [
            {"variable": "record", "field": "id", "as": "record_id"},
            {"variable": "record", "field": "category", "as": "category"},
            {"variable": "record", "field": "lower_bound", "as": "lower_bound"},
            {"variable": "record", "field": "upper_bound", "as": "upper_bound"}
          ]
        }
      },
      {
        "graph": {"patterns": [{"objects": [{"class": "temp01", "variable": "temp01", "idx": 0}]}], "pattern_logic": "and"},
        "output": {
          "to_user": true,
          "fields": [
            {"variable": "temp01", "field": "category", "as": "category"},
            {"variable": "temp01", "field": "lower_bound", "as": "lower_bound"},
            {"variable": "temp01", "field": "upper_bound", "as": "upper_bound"},
            {
              "variable": "temp01",
              "field": "record_id",
              "function": "count",
              "distinct": true,
              "as": "record_count"
            },
            {"expr": "(temp01.lower_bound / temp01.upper_bound) * 100", "as": "bound_percent"}
          ],
          "sort": {
            "fields": [
              {"field": "record_count", "order": "desc"},
              {"variable": "temp01", "field": "category", "order": "asc"},
              {"variable": "temp01", "field": "lower_bound", "order": "asc"},
              {"variable": "temp01", "field": "upper_bound", "order": "asc"}
            ]
          },
          "limit": {"count": 100, "offset": 0},
          "group_by": {
            "fields": [
              {"variable": "temp01", "field": "category"},
              {"variable": "temp01", "field": "lower_bound"},
              {"variable": "temp01", "field": "upper_bound"}
            ],
            "having": [
              {
                "variable": "temp01",
                "field": "record_id",
                "function": "count",
                "distinct": true,
                "operator": ">",
                "value": 5
              }
            ]
          }
        }
      }
    ]
  }
}
```

### 执行结果

执行 `execute-dsl @query.json`。后端接口接收单个 DSL 对象并从凭据识别调用主体与域。数据行位于 `data[0].answer`，每行以输出 `as` 别名作为键。Python 函数调用 `query_runtime.query(dsl)` 传入 DSL 字典时返回同样的行数组。请保留空值与数据源上限信息；被截断的响应会在 `data[0]` 中包含 `truncated: true`、`rowLimit` 与 `truncationHint`。空的部分结果不能证明不存在匹配对象。
