# ontomap 规范

`get-ontomap` 调用 `GET /api/data-query/admin/getSchema`；`set-ontomap` 调用 `POST /api/data-query/admin/setSchema`，请求体即完整 ontomap 对象，**整份替换**该域的 ontomap（不与旧值合并）。

> **回读说明**：`get-ontomap` 返回服务端规范化后的对象，关系上实际存在的 `type`、`linkTable`、`linkTableFromField`、`linkTableToField` 会原样回读；每个类对象可能带回服务端字段（如 `classToCard: null`、`instanceToCard: null`）。核对写入是否生效时，以语义与字段结构等价为准，而非原始 JSON 字符串逐字相等；编辑时须保留回读到的关系字段。

| 字段 | 写法与语义 |
| --- | --- |
| `datasetDesc` | 整个数据集的业务说明，写入编程与问题拆分提示词。用模型应答语言写清业务含义、单位和枚举取值。 |
| `classList` | 该域包含的具体类名列表，应与 `classDefs` 中的 `name` 一致；不包含 Interface。 |
| `interfaceList` | 该域包含的 Interface 名列表，由服务端按 `interfaceDefs` 规范化生成，不应手写为另一套名称来源。 |
| `interfaceDefs` | Interface 契约数组，字段：`name`、`showName`、`desc`、`attrs`、`relationships`、可选 `actionDefs`。与 `classDefs` 同存于一份 ontomap，但表示独立类型，不是物理表，也不叫 Definition。 |
| `interfaceImplementations` | 具体类实现 Interface 的映射数组，字段：`interface`、`className`、`attributes`、`relationships`、`actions`。类通过这里实现 Interface，而不是在 `classDefs` 中增加 Interface 名。 |
| 类的 `name` | SQL 表名或 Elasticsearch/OpenSearch 索引名。ontomap 内部按完整字符串匹配类名；仅当保存的名字本身不含 `/` 时才接受多写一个前导 `/`。关系型适配器将其原样、不加引号地拼进 `FROM`/`JOIN`，不补 schema 前缀也不改大小写（schema 写在 JDBC URL 中，如 PostgreSQL 的 `currentSchema`）。Elasticsearch/OpenSearch 由它推导物理索引：去首尾空白、转小写、`/` 与 `a-z0-9_-` 以外的每个字符改为 `_`，若以 `-`、`_`、`+` 或 `.` 开头则加前缀 `i`；仅名字等于该推导结果的现有索引可被访问。 |
| 类的 `showName` | 显示名，供界面和问题拆分子图展示；不是 SQL 表名，也不替代类描述。 |
| 类的 `desc` | 提示词中的类描述，用业务语言写清含义、单位与口径。 |
| 属性的 `name` | SQL 列名或搜索文档字段名。关系型适配器按 `alias.column` 原样不加引号拼接，匹配规则与类名一致。 |
| 属性的 `showName` | 属性显示名，随 ontomap 保存和返回；schema 文本与 SQL 使用 `name` 和 `desc`。 |
| 属性的 `desc` | 模型读取的字段说明，用业务语言写清含义、单位和枚举取值。 |
| 属性的 `options` | 可选值清单，仅用于 `varchar`/`text` 和数值属性，格式 `[{"value": …, "label": …, "tone": …}]`。`value` 必填、属性内唯一且类型与属性一致；`label` 为替代显示名；`tone` 取 `default`、`info`、`success`、`warning`、`danger` 之一。仅影响展示，不参与数据校验；无可选值时省略该键。 |
| `type` | 取 `varchar`、`text`、`int`、`long`、`double`、`date`、`timestamp`、`vector` 之一，按真实列映射选取。`vector` 存 JSON 数组形式的资源引用文本（含 `path`、`text` 与可选 `name`），不按等值/范围比较。 |
| `bizzKey` | 类的显示字段（业务键）：建类时通过 `set-ontomap`（或本体管理界面属性上的「业务键」）把一个让人认得出该对象的属性（如姓名、名称、单号）设为 `true`（拿不准就问用户）；没配时，界面上对象一律显示主键。DSL 查询漏选该列时 `true` 也会自动补入结果（取数员生成的 SQL 不读此标志），其余属性设 `false`。 |
| `enable` | `true` 才纳入 schema 文本与 SQL，`false` 隐藏该列；缺省按启用处理，建议显式写 `true`。 |
| `primaryKey` | 每个类**恰好一个** `true`，且必须满足 `enable: true`、`type: "varchar"`，否则保存失败。类型声明不转换底层数据；源键不是字符型时需先用获准的数据工具建立兼容映射（如视图或字符串主键列）。 |
| 关系的 key | 关系类型标识符（字母、数字、`_`），按 `来源类_动词_目标类` 写成主谓宾短语（如 `emp_belongs_to_dept`），不要只拼两端类名（`emp_dept`）。模型将其复制进 DSL，真实语义由 `desc` 承载。 |
| 关系的 `type` | `fk`、`n:n`、`graph` 之一。省略时按旧规则推断（有 `linkTable` → `n:n`，有 `fromField`/`toField` → `fk`，否则 → `graph`）。新建关系建议显式写出 `type`。 |
| `fromClass`、`toClass` | 两端的类 `name`。方向从 `fromClass` 指向 `toClass`，方向本身是语义的一部分。 |
| `fromField` | `fromClass` 上实际存在的连接列：`fk` 时为外键列，`n:n` 时为 `fromClass` 主键列（通常为 `id`）。`list-datasources` 返回 `requiresJoinFields: true` 时必填。 |
| `toField` | `toClass` 上实际存在的连接列：`fk` 时连接条件为 `fromClass.fromField = toClass.toField`，`n:n` 时为 `toClass` 主键列（通常为 `id`）。图数据源 `requiresJoinFields: false` 时使用原生边。 |
| `linkTable` | 仅 `n:n`：中间表名，按类名规则原样拼进 SQL；`set-ontomap` 只保存语义，需要建表时显式调用 `materialize` 指定该关系。 |
| `linkTableFromField` | 仅 `n:n`：中间表中存 `fromClass` 主键的列。 |
| `linkTableToField` | 仅 `n:n`：中间表中存 `toClass` 主键的列，必须与 `linkTableFromField` 不同。 |
| 关系的 `desc` | 关系说明，必须写成从 `fromClass` 到 `toClass` 成立的**谓语**（动词短语），详见下方规范。 |

### Interface 定义与映射

`classList` / `classDefs` 仍只描述具体类及其物理映射。Interface 使用同一份 ontomap 中的独立结构，产品页面将“类”和“Interface”分在两个位置维护，但 `get-ontomap` / `set-ontomap` 读写的是同一个 `json_rule`。

- Interface 名称在同一域内与类名及其他 Interface 名共同保持唯一；使用可读、稳定的业务名，不使用随机 UUID。
- Interface 是共享契约，不可实例化为物理对象，不支持继承另一个 Interface，也不定义 `methods`、读方法或写方法。
- 同一 Interface 的全部实现类必须属于同一个 adapter source。Interface 关系及其实现类上映射的具体关系也不能跨 adapter source。
- Interface 属性契约至少一个；每个属性包含 `name`、`type`、`required`，可带 `showName`、`attrDesc`。`__ontomato_` 前缀为平台身份字段保留，不能用作 Interface 属性名。
- Interface 关系契约是数组项 `{name, target: {kind: "class" | "interface", name}, direction: "outgoing" | "incoming", cardinality: "one" | "many", required, description}`。`direction` 缺省为 `outgoing`：`outgoing` 表示当前 Interface 是起点、目标是对端；`incoming` 表示目标是对端起点、当前 Interface 是终点。`target` 始终表示对端类型；`target.kind: "interface"` 表示到另一个 Interface 的关联关系，不是 Interface 继承。
- `interfaceImplementations[].attributes` 把 Interface 属性名映射到实现类的已启用属性名，类型必须一致；必填属性必须有映射。
- `interfaceImplementations[].relationships` 把 Interface 关系名映射为 `{relation: 具体关系名, targetClass: 对端具体类名}`。`targetClass` 始终是契约对端类型的实现类；若契约目标是 Interface，`targetClass` 必须实现该目标 Interface。`direction: "outgoing"` 时具体关系的 `fromclass` 必须是实现类、`toclass` 必须是 `targetClass`；`direction: "incoming"` 时具体关系的 `fromclass` 必须是 `targetClass`、`toclass` 必须是实现类。
- 反向关系示例：Interface `AlertRecord` 由 `alert` 实现，关系契约 `belongs_to_airport` 指向类 `airport` 且 `direction: "incoming"`，映射为 `{relation: "airport_has_alert", targetClass: "airport"}`；对应具体关系是 `airport -> alert`。
- `actionDefs` 声明动作契约：`{name, showName, required, description, parameters: [{name, type, description}]}`。`parameters` 至少一项，第一项必须固定为 `{"name":"objectKey","type":"TYPE_STRING"}`；`objectKey` 可以为空值；动作契约不支持 `TYPE_FILE` 参数。
- `interfaceImplementations[].actions` 是 `interface actionDef name -> 具体 Action ID` 的映射，不是内联代码。映射的 Action 必须在同一域、为写 Action、`approvalMode` 为自动执行、无 `TYPE_FILE` 参数，且参数名称、类型和顺序与 `actionDefs` 完全一致。必填动作在每个实现类上必须有映射。
- `contractHash` 是服务端根据契约生成的只读校验值，回读结果会带有它；不要把它当作业务配置字段手工维护。

当前内置适配器中，启用 Interface 读能力的包括 PostgreSQL、MySQL、SQL Server、ClickHouse、GaussDB、DuckDB、MongoDB、Neo4j、ArangoDB 和 TDengine；M3、Elasticsearch 和 OpenSearch 尚未支持，保存实现映射或切换数据源时会被拒绝。其他适配器以数据源能力标记为准。

Interface 定义与实现映射示例（追加到同一 ontomap；`<actionId>` 替换为当前域中已保存的具体 Action ID）：

```json
{
  "interfaceDefs": [
    {
      "name": "Facility",
      "showName": "设施",
      "desc": "机场与工厂共享的设施契约",
      "attrs": [
        {
          "name": "code",
          "showName": "设施编码",
          "type": "varchar",
          "required": true,
          "attrDesc": "设施业务编码"
        },
        {
          "name": "name",
          "showName": "设施名称",
          "type": "varchar",
          "required": true,
          "attrDesc": "设施显示名称"
        }
      ],
      "relationships": [
        {
          "name": "facility_has_alert",
          "target": {"kind": "class", "name": "alert"},
          "direction": "outgoing",
          "cardinality": "many",
          "required": true,
          "description": "存在告警"
        }
      ],
      "actionDefs": [
        {
          "name": "ensureAlert",
          "showName": "确保告警",
          "required": true,
          "description": "为指定设施确保一条告警",
          "parameters": [
            {"name": "objectKey", "type": "TYPE_STRING", "description": "设施具体主键，可为空"},
            {"name": "severity", "type": "TYPE_STRING", "description": "告警级别"}
          ]
        }
      ]
    }
  ],
  "interfaceImplementations": [
    {
      "interface": "Facility",
      "className": "airport",
      "attributes": {
        "code": "airport_code",
        "name": "airport_name"
      },
      "relationships": {
        "facility_has_alert": {
          "relation": "airport_has_alert",
          "targetClass": "alert"
        }
      },
      "actions": {
        "ensureAlert": "<actionId>"
      }
    }
  ]
}
```

### 三种关系实现：fk、n:n、graph

- **`fk`**：一端持有另一端主键，`fromField` 与 `toField` 是两张表上的真实列；连接条件 `fromClass.fromField = toClass.toField`。
- **`n:n`**：通过中间表实现。`fromField`/`toField` 写两端各自主键列，`linkTable` 为中间表，`linkTableFromField`/`linkTableToField` 为中间表中存两端主键的两个不同列。`set-ontomap` 只保存语义；支持的关系型适配器通过显式 `materialize` 创建缺失中间表，不支持时再走结构提案。关系型适配器按中间表 join，若实际数据多对多但声明为 `fk` 会被拒绝；图适配器（如 Neo4j）将 `n:n` 实现为原生关系，不物化 `linkTable`。
- **`graph`**：图数据源的原生边，无需 `fromField`/`toField`。

`n:n` 关系定义示例：

```json
{
  "relationshipDefs": {
    "student_has_guardian": {
      "fromClass": "student",
      "toClass": "guardian",
      "type": "n:n",
      "fromField": "id",
      "toField": "id",
      "linkTable": "student_guardian_link",
      "linkTableFromField": "student_id",
      "linkTableToField": "guardian_id",
      "desc": "有监护人"
    }
  }
}
```

对应物理中间表（支持的关系型适配器可由 `materialize` 创建；仅在不能物化时提交到 `propose-schema`）：

```sql
CREATE TABLE student_guardian_link (
  student_id varchar NOT NULL,
  guardian_id varchar NOT NULL,
  PRIMARY KEY (student_id, guardian_id)
);
```

验收 `n:n` 时至少从两个方向各查一次（`student -> guardian` 与 `guardian -> student`），并确认中间表无重复配对。

### 关系按主谓宾命名

每条关系的 `desc` 必须写成从 `fromClass` 到 `toClass` 成立的**谓语**（动词短语），而不是把两端类名拼起来的名词短语：

| 这么写（谓语） | 不要这么写（名词短语） |
| --- | --- |
| `属于` | `员工与部门` |
| `位于` | `公司与城市的关系` |
| `包含` | `订单明细` |
| `是…的父级` | `父子` |
| `管理` | `管理员` |

- 把「`fromClass` + `desc` + `toClass`」读成主谓宾，动作主体必须准确：`emp --属于--> dept`，反向则写 `dept --包含--> emp`。
- 全模型方向统一：有流向的从主动方/原因指向被动方/结果（`客户 --提交--> 订单`）；归属类从部分指向整体（`属于`）。避免「由…」「被…」「来自…」等被动表述。
- 近义词收敛：同一动词在全模型中只表达一种含义，`属于`/`隶属于`/`归属` 选一统一。
- `desc` 只放谓语，不重复两端类名，也不夹带括号口径或视角说明。
- 自关联（两端同类）和同一对类之间的多条关系，靠谓语区分方向与角色（如 `管理`、`汇报给`、`是…的项目经理`、`是…的成员`）。
- 用模型应答语言书写短语，不写成整句。此规则仅约束关系的 key 与 `desc`；`datasetDesc`、类的 `desc`、属性的 `desc` 仍用业务名词、单位和枚举说明。

### 最小 ontomap 示例

```json
{
  "datasetDesc": "员工与部门基础数据",
  "classList": ["dept", "emp"],
  "classDefs": [
    {
      "name": "dept",
      "showName": "部门",
      "desc": "组织内的部门",
      "attrs": [
        {
          "name": "id",
          "showName": "ID",
          "desc": "部门主键",
          "type": "varchar",
          "bizzKey": true,
          "enable": true,
          "primaryKey": true
        },
        {
          "name": "name",
          "showName": "名称",
          "desc": "部门名称",
          "type": "varchar",
          "bizzKey": true,
          "enable": true,
          "primaryKey": false
        }
      ]
    },
    {
      "name": "emp",
      "showName": "员工",
      "desc": "在职员工",
      "attrs": [
        {
          "name": "id",
          "showName": "ID",
          "desc": "员工主键",
          "type": "varchar",
          "bizzKey": true,
          "enable": true,
          "primaryKey": true
        },
        {
          "name": "dept_id",
          "showName": "部门",
          "desc": "所属部门 ID",
          "type": "varchar",
          "bizzKey": false,
          "enable": true,
          "primaryKey": false
        },
        {
          "name": "age",
          "showName": "年龄",
          "desc": "员工年龄（岁）",
          "type": "int",
          "bizzKey": false,
          "enable": true,
          "primaryKey": false
        }
      ]
    }
  ],
  "relationshipDefs": {
    "emp_belongs_to_dept": {
      "fromClass": "emp",
      "toClass": "dept",
      "type": "fk",
      "desc": "属于",
      "fromField": "dept_id",
      "toField": "id"
    }
  }
}
```
