# 绑定读参数与监听组件事件

在组件单页（`sdk read docs/components/<ComponentId>.md`，目录见 `sdk read docs/components.md`）查看其数据（Data）与事件（Events）两节，用 `panel type <type-id> --read <name>` 查看读参数签名。在投影文件中，把 `data.<name>.params` 里的读参数映射为 `{ "literal": 值 }`，或映射为 `{ "input": "<端口>" }` 指向投影 `inputs` 中声明的端口；未写进 `params` 的读参数即为同名输入。放置的 `inputs` 为每个端口供值，来源可以是 `{ "state" }`、`{ "state", "field" }`、`{ "literal" }` 或其他成员的 `{ "output" }`（见 [FIELDS.md](../FIELDS.md)）。组件自带的运行期参数（如 search/page/cursor）未绑定时由组件自动提供。

组件事件直接在 `<projection>` 上监听（`@choose`、`@navigate`、`@saved`、`@discarded`、`@done`）。

### 客户 `ObjectType` 列表（`query`）的服务端字段筛选与排序

客户本体的 `query` 读法（以及 `platform:ObjectType.instances`）接受可选参数 `filters`（`recordFilters`）与 `sort`（`recordSort`），在服务端对整个类先筛选排序、再统计 `total` 与分页（查看者须对所引用的每个字段有读权限）：
  - `filters`：`{ field, operator, value? }` 组成的 JSON 数组，各条件按逻辑**与**组合。`operator` 支持 `"eq"`、`"ne"`、`"contains"`（`value` 须为字符串）、`"gt"`、`"lt"`、`"gte"`、`"lte"`、`"null"` 与 `"notnull"`（`"null"`、`"notnull"` 不得带 `value`，其余运算符须带 `string | number | boolean` 标量 `value`）。
  - `sort`：JSON 对象 `{ field, order: "asc" | "desc" }`（类主键自动追加为稳定的次级排序键）。
  - 在 `manifest.state` 中把 `filters` 与 `sort` 声明为 `{ "type": { "kind": "json" }, "default": null }`（`null` 表示不传该参数），在列表投影上声明同名 `json` 输入并把读参数映射过去，在放置的 `inputs` 中接到状态，筛选/排序控件放进 `<template #filters>`（并在 `@clear-filters` 中一并清空）。`filters` 或 `sort` 变化时 `ObjectList` 自动回到第 1 页。

`panels/<panelId>/panel.json` 片段：

```json
{
  "manifest": {
    "state": {
      "selected": { "type": { "kind": "object", "objectType": "WorkItem" }, "deepLink": true },
      "search": { "type": { "kind": "scalar", "type": "string" }, "default": "", "deepLink": true },
      "listFilters": { "type": { "kind": "json" }, "default": null },
      "listSort": { "type": { "kind": "json" }, "default": null }
    },
    "members": {
      "list": {
        "target": { "projectionId": "<list-projection-id>" },
        "inputs": {
          "search": { "state": "search" },
          "filters": { "state": "listFilters" },
          "sort": { "state": "listSort" }
        },
        "outputs": {
          "selected": { "state": "selected" },
          "search": { "state": "search" }
        }
      }
    }
  }
}
```

`projections/<list-projection-id>.json`：

```json
{
  "name": "Work items",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:ObjectList",
  "inputs": {
    "search": { "kind": "scalar", "type": "string" },
    "filters": { "kind": "json" },
    "sort": { "kind": "json" }
  },
  "outputs": {
    "selected": { "kind": "object", "objectType": "WorkItem" },
    "search": { "kind": "scalar", "type": "string" }
  },
  "data": {
    "rows": {
      "source": { "type": { "kind": "ObjectType", "id": "WorkItem" } },
      "read": "query",
      "params": {
        "search": { "input": "search" },
        "filters": { "input": "filters" },
        "sort": { "input": "sort" }
      }
    }
  },
  "config": { "layout": "table", "pagination": "pages", "pageSize": 20 }
}
```

写入 `listFilters` 与 `listSort` 的示例（单个字段用 `set(name, value)`，多个字段原子更新用 `setState(patch)`）：

```js
instance.state.set("listFilters", [
  { field: "category", operator: "eq", value: "teaching" },
  { field: "status", operator: "ne", value: "archived" },
]);
instance.state.set("listSort", { field: "updated_at", order: "desc" });
// 清空筛选 / 排序（或原子清空：instance.state.setState({ listFilters: null, listSort: null })）：
instance.state.set("listFilters", null);
instance.state.set("listSort", null);
```
