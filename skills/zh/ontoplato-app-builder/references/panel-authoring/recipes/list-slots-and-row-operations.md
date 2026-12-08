# 自定义列表列、行详情与逐行操作

逐行的操作按钮与本地按钮（弹窗/导航）用 `ObjectList` 内置的 `config.rowActions`；要定制列表的某一部分而不替换整张表，用标准 Vue 插槽（`#cell-<key>`、`#cell`、`#actions`、`#row-detail`、`#card`、`#empty`）。

- **列：** 列名取属主的字段标签；只有需要改写时才加 `labelKey`。
- **操作布局：** `rowActions.items` 放操作项（`kind: "operation"`，`operation` 指投影的本地操作名）或本地动作（`kind: "local"`、`id`、可选 `to`），可用 `when` 与 `disabledWhen` 按属主字段门控。不可用的操作保持禁用并显示属主给出的原因，除非设了 `hideWhenUnavailable`。条目与操作列的选项见 `sdk read docs/components/ObjectList.md`。
- **插槽与事件不传原始行：** `ObjectList` 从不把原始 `row` 对象传给面板插槽或事件。
  - `#cell-<columnKey>` 与 `#cell` 接收 `{ ref, index, column, value, displayText, tone, operations, runOperation }`——只把 `value` / `displayText` / `tone` 交给展示组件；不要在模板中读取原始行记录字段或做计算。
  - `#actions` 接收 `{ ref, index, operations, runOperation }`。
  - `#row-detail` 接收 `{ ref, index, collapse }`——给声明了对象输入 `target` 的嵌套投影传 `:inputs="{ target: ref }"`。
  - `#row-detail` 展开支持 `rowActivation: "click" | "dblclick" | "expand"`（`"expand"` 在整行点击或 `Enter`/`Space` 时切换行内详情，带尾部箭头，并对脏表单做离开确认），以及受控的 `expandedKeys`（`v-model:expandedKeys`，或把 `expandedKeys` 输入与输出接到公开状态，以支持深链或 `present`）。需要单独的完整详情编辑器时，用绑定公开选中状态的抽屉或详情投影。
  - `runOperation(localName, overrides?)` 只接受该行操作白名单中声明的参数。

`panels/<panelId>/panel.json` 片段：

```json
{
  "manifest": {
    "state": {
      "selected": { "type": { "kind": "object", "objectType": "Order" }, "deepLink": true }
    },
    "components": {
      "status-pill-cell": "domain-component:11111111-1111-4111-8111-111111111111"
    },
    "members": {
      "orders": {
        "target": { "projectionId": "<orders-projection-id>" },
        "outputs": { "selected": { "state": "selected" } }
      },
      "rowDetail": { "target": { "projectionId": "<row-detail-projection-id>" } }
    }
  }
}
```

`projections/<orders-projection-id>.json`：

```json
{
  "name": "Orders",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:ObjectList",
  "inputs": {},
  "outputs": { "selected": { "kind": "object", "objectType": "Order" } },
  "data": {
    "rows": { "source": { "type": { "kind": "ObjectType", "id": "Order" } }, "read": "query", "params": {} }
  },
  "operations": {
    "cancel": { "operation": { "kind": "Action", "id": "order.cancel" }, "target": { "row": true } }
  },
  "config": {
    "columns": [
      { "key": "order_no", "width": "240px" },
      { "key": "status", "kind": "tag", "width": 120 }
    ],
    "rowActions": {
      "maxVisible": 2,
      "items": [
        { "kind": "local", "id": "edit", "labelKey": "action.edit" },
        { "kind": "operation", "operation": "cancel", "when": { "field": "status", "equals": "open" } }
      ]
    }
  }
}
```

`projections/<row-detail-projection-id>.json`：

```json
{
  "name": "Order row detail",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:ObjectSummary",
  "inputs": { "target": { "kind": "object", "objectType": "Order" } },
  "outputs": {},
  "data": {
    "record": { "source": { "object": { "input": "target" } }, "read": "record", "params": {} }
  },
  "config": {}
}
```

```html
<projection slot="orders" @row-action="onRowAction">
  <template #cell-status="{ value, displayText, tone }">
    <status-pill-cell :value="value" :text="displayText" :tone="tone"></status-pill-cell>
  </template>
  <template #row-detail="{ ref }">
    <projection slot="rowDetail" :inputs="{ target: ref }"></projection>
  </template>
</projection>
```

`ObjectForm` 中的字段级选择器或自定义输入放在 `#field-<dotPath>` 中（例如 `#field-skills`、`#field-settings.mode`，数组行用 `#field-items.*.skillId`）。`ReferencePicker` 与 `RecordGraph` 会自动连到所在表单字段；`ReferencePicker` 在选项读取失败时还提供原位重试，并可用 `refreshable: true` 手动刷新选项。

准备域组件（`component.json`、`component.html` 与可选的 `component.mjs`）并检查应用源码。经 `manifest.components` 挂载的插槽专用组件省略 `declaration.data`；不接受顶层 `description` 与 `declaration.visibility`，`ports` 须为 `{ props, events, slots }`，`config`/`operations` 为数组：

```json
{
  "name": "StatusPillCell",
  "publicationAccess": { "kind": "domain" },
  "declaration": {
    "role": "presentation",
    "meaning": "Compact status pill inside ObjectList cell slots",
    "config": [],
    "inputs": {},
    "outputs": {},
    "operations": [],
    "ports": { "props": [], "events": [], "slots": [] }
  }
}
```

预览并经用户确认后，在应用构建器中发布。

```sh
node <this-skill>/scripts/ontomato.mjs component register ./status-pill-cell
node <this-skill>/scripts/ontomato.mjs panel check ./my-app
```
