# 客户 `ObjectType` 表单与无目标动作

客户本体类（如 `Student`、`Course`、`Order`）通过平台通用读法 `form` / `createForm` 搭配已发布的 `Action`，支持标准的 `ObjectForm` 编辑与新建。下面每个示例都是 `projections/<projectionId>.json` 中的投影文件，由 `panel.json` 放置（见 [FIELDS.md](../FIELDS.md)）。

### 1. 编辑已有客户对象（`ObjectForm` + 有目标 `Action`）

- 声明一个对象输入 `target`，从 `source: { "object": { "input": "target" } }` 读取 `form`，并在 `operations.save` 下绑定写 `Action`，其 `target` 为 `{ "input": "target" }`。放置时把 `inputs.target` 接到选中对象状态。
- **可编辑字段严格由所绑定的保存 `Action` 及其参数接线决定：**
  - 未在 `params` 中显式列出的 Action 参数，按同名直接对应表单字段 `/<param>`。
  - 名称不同或嵌套的表单属性，用 `{ "formField": "/pointer" }` 映射到 Action 参数。
  - 用 `{ "formFields": { "key": "/pointer", ... } }` 把多个表单字段打包成一个 JSON 对象参数。
  - 固定值或来自输入的参数用 `{ "literal": value }` 或 `{ "input": "portName" }`。
  - **所绑定 Action 不接收的属性自动显示为只读。** 保存 Action 的参数要覆盖用户与智能体需要编辑的每个属性。
  - **清空可空字段：** 清空原本有值的可空字段时会显式提交 `""`（JSON 参数为 `"null"`），确保有意的清空不会被丢弃。文本属性目前还无法区分数据库 `NULL` 与 `""`。

```json
{
  "name": "Student form",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:ObjectForm",
  "inputs": { "target": { "kind": "object", "objectType": "Student" } },
  "outputs": {},
  "data": {
    "form": { "source": { "object": { "input": "target" } }, "read": "form", "params": {} }
  },
  "operations": {
    "save": {
      "operation": { "kind": "Action", "id": "action-update-student" },
      "target": { "input": "target" },
      "params": {
        "student_name": { "formField": "/name" },
        "profile": { "formFields": { "grade": "/grade", "note": "/remark" } }
      }
    }
  },
  "config": { "actions": "none" }
}
```

对应的放置：`"studentForm": { "target": { "projectionId": "<student-form-projection-id>" }, "inputs": { "target": { "state": "selected" } } }`。

### 2. 新建客户对象或执行全局动作（无目标 `Action`）

- 无目标的客户 Action（新建对象、导入、批量生成等）**不另造新的 `kind`**。在作者类型表中，它们以 Action ID 为唯一键、只出现一次，位于顶层 `operations` 下，带 `target: { source: "none" }` 与 `affects: ["Order", ...]`，用于发现与写后自动刷新。
  - `panel type <ObjectType>` 会在 `targetlessOperations` 下直接列出 `affects` 含 `<ObjectType>` 的顶层无目标 Action（标注 `targetless: true` 与 `callTarget: null`）；运行 `panel type --all` 可查看全部顶层无目标 Action（含未声明 `affects` 的）。
- **示例 A —— 新建模式的 `ObjectForm` 绑定无目标 `Action`**（不声明目标输入，操作也不写 `target`）：

```json
{
  "name": "New order",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:ObjectForm",
  "inputs": {},
  "outputs": {},
  "data": {
    "createForm": { "source": { "type": { "kind": "ObjectType", "id": "Order" } }, "read": "createForm", "params": {} }
  },
  "operations": {
    "save": {
      "operation": { "kind": "Action", "id": "action-create-order" },
      "params": { "customer_name": { "formField": "/customer" } }
    }
  },
  "config": { "actions": "create-only" }
}
```

- **示例 B —— `OperationButton` 绑定无目标 `Action`：** 不声明目标输入，操作也不写 `target`。Action 声明了 `values` 参数时，点击按钮会自动打开参数收集弹窗、校验输入、确认，并以 `target: null` 派发：

```json
{
  "name": "New order button",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:OperationButton",
  "inputs": {},
  "outputs": {},
  "operations": {
    "create": { "operation": { "kind": "Action", "id": "action-create-order" } }
  },
  "config": { "operation": "create", "label": "New Order", "type": "primary", "icon": "plus" }
}
```

有目标的 `OperationButton` 见[调用属主操作](invoke-owner-operations.md)。

### 3. 新建之后（`@saved`）

`saved` 携带 `{ className, primaryKey }`。其中的键来自新建属主回报的 `created` 标识（`{ kind: "success", created: { objectType, primaryKey } }`，平台以 `operation.created` 传递）；属主未回报时为 `null`。普通结果文本与 `affected.objects` 都不承载新建标识。

1. **有键时：** 关闭新建弹窗，选中或打开新对象的详情（`panelAddress(DETAIL_PATH, { selected: saved.primaryKey })`）。
2. **无键时：** 关闭或重置新建表单/弹窗，由 `affected.objectTypes`（`affects`）刷新同类列表与指标（人与智能体行为一致）。需要直接跳到新记录时，由 Action 拥有者在能力层返回新建对象的标识。

### 4. 当前能力边界（客户表单与无目标 Action）

1. **受限数据范围的授权会拒绝无目标新建（`ACTION_TARGET_OUT_OF_SCOPE`）：** 某角色若只在受限数据范围（而非不限范围）下被授予无目标新建 Action，属主会以 `ACTION_TARGET_OUT_OF_SCOPE` 拒绝执行，人与智能体一样。
2. **缺少 `affects` 时新建后不自动刷新：** 新建 Action 若省略 `affects`（受影响的对象类型），该类的列表与指标在新建后**不会**自动刷新。新建 Action 一律声明 `affects`。

### 5. 跨成员写入提交表单草稿

由**另一个**成员上声明的操作提交某个表单成员当前草稿时，在该成员的放置中把操作本地名映射到表单成员：`"operationDrafts": { "<operation>": { "slot": "<formMemberKey>" } }`，让平台与智能体知道提交的是哪份表单草稿。
