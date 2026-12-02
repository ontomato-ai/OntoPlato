# 管理页起手与常用接线

先从[页面模板](templates/README.md)选择匹配版式：

- 多列目录配全宽详情：选[双入口目录与详情](templates/two-entry-catalog-detail/README.md)。
- 列表常驻编辑区旁：选[左列表与详情编辑](templates/list-detail-edit/README.md)。
- 表格行内操作与弹窗分签编辑：选[表格与弹窗编辑](templates/table-inline-modal-edit/README.md)。
- 多个入口共享同一上下文值：选[应用外框](templates/app-frame/README.md)。

按类型表生成目录页 + 详情页脚手架：

```sh
node <this-skill>/scripts/ontomato.mjs panel scaffold platform:AgentDefinition ./agents-panel --id app-my-agent-management
```

生成目录包含根 `application.json`、`panels/` 下的目录与详情面板以及 `projections/` 下的投影定义。运行 `panel check ./agents-panel` 检查读法、列与准入，在应用构建器中发布后按 `entry` 返回路径打开。

用 `panel type <type-id>` 核对读法与操作：
- **客户本体类**（如 `Student`、`Order`）：列出平台通用读法（`query`、`record`、`form`、`createForm`）、目标动作以及 `affects` 包含该类的顶层无目标动作（`targetlessOperations`，`target: { source: "none" }`、`callTarget: null`）；运行 `panel type --all` 查看全部顶层无目标动作。
- **`platform:*` 类型**（如 `platform:Relationship`、`platform:Application`）：列出平台内置读法与管理操作。

`panel scaffold` 可重复传 `--operation <id>` 在详情 `<page-header #actions>` 中添加单记录 `OperationButton`，传 `--batch <id>` 为勾选行添加批量操作按钮。

## 常见效果与接线

| 效果 | 写法 |
| --- | --- |
| 列表搜索 | 服务端搜索将 `data.rows` 绑到带 `search` 参数的读法；完整未分页 `panelRecordList` 本地搜索绑定 `state.search` 或设 `searchable: true`。 |
| 共享搜索词或写入地址 | 将 `state.search` 接到标量公开状态（`deepLink: true`），并复用到其他带 `search` 参数的成员。 |
| 带计数的状态页签 | 使用 `SegmentedControl`（`data.counts` + `state.value`），列表同步接 `state.status`。 |
| 页头/工具栏显示条数 | 读取 `usePanelOutput("list", "total")`（严格用属主返回总数，缺时为 `null`，绝不拿 `0` 或 `rows.length` 冒充）、`loadedCount`（当前页/批行数）或 `filteredCount`（仅完整未分页列表的本地匹配数）。 |
| 分页 | `ObjectList.data.rows` 绑定分页读法（`panelRecordQuery`），按需配置 `config.pageSize` 与 `config.pagination`（`"pages"` 或 `"cursor"`）。 |
| 客户类服务端字段筛选与排序 | 声明 `json` 公开状态（`default: null`），将 `data.rows` 绑定到 `{ read: "query", params: { filters: { state: "listFilters" }, sort: { state: "listSort" } } }`（`filters` 为 AND 组合数组，`sort` 为 `{ field, order: "asc" \| "desc" }`，在统计 `total` 与分页前全类执行）；控件放 `#filters`，`@clear-filters` 清空。 |
| 页签条、动态列与 CSV 导出 | `ObjectList` 设 `config.layout: "tabs"`（配 `#tabs-extra`）呈水平页签；`dynamicColumns: true` 从属主 `fieldLabels`/`fields` 推导列；`showColumnToggle: true` 支持列显隐；`exportable: true` 导出当前页 CSV。 |
| 分组拖拽网格（如仪表盘卡片） | 使用 `GroupedGrid`（`data.rows` 与可选父级 `data.record` + `groupsField`）、`#item` 插槽、显式 `{ type, operation, target: "row" }` 行操作，并用 `<projection ref>.refresh()` 原位刷新单个子成员。 |
| 内联对话入口页 | 放置 `ConversationEntry`（`presentation="inline"`）并在 `panelUses` 中设 `"pageComposer": "none"` 隐藏底部悬浮输入框。 |
| 全宽目录 → 详情 | 声明双入口并对详情设 `inMenu: false`。目录 `@choose` 用 `panelAddress(DETAIL_PATH, { selected: item.primaryKey })` 跳转；详情顶部放 `<page-header :title="..." :back-label="..." :draft="formDraft" @back="goBack">`，`goBack` 调用 `navigateBack(CATALOG_PATH)`。 |
| 居中弹窗新建、页头保存编辑 | 声明 `creating`（`deepLink: false`），目录主按钮打开居中 `<sdk-dialog>`，用 `v-if` 挂载 `createForm`（仅必填字段、`config.actions: "create-only"`）；`@saved` 关窗并在返回主键时跳详情。独立编辑表单用 `usePanelFormDraft` 接入页头操作。 |
| 弹窗选择添加项 | 使用 `PickerDialog` 绑 `data.options` 或 `data.rows` 及 `state.open`/`state.selected`（均为 `deepLink: false`），确认时调用已登记面板操作或写入表单字段，额外控件放 `#extra`（详见[控件与护栏](panel-authoring/recipes/controls-and-guardrails.md#用-pickerdialog-弹窗选择添加项)）。 |
| 客户对象类表单与动作 | 详见[客户对象表单与动作](panel-authoring/recipes/customer-object-forms-and-actions.md)（字段接线、无目标动作与清空语义）。 |
| 页头单个业务操作 | 声明 `OperationButton`（`operation`、`target: "selected"`、可选 `hideWhenUnavailable: true`）并放入 `<page-header #actions>`。 |
| 批量操作 | 用 `panel type <type-id>` 确认操作声明 `batch: true`，将列表 `state.checked` 与按钮 `target` 接到同一对象引用列表，按钮放 `#batch-actions`。 |
| 分栏/卡片内详情头 | 使用 `ObjectHeader`（`target: "selected"`、`data.record`、声明 `operations`），配合 `ObjectSummary`（`config.showTitle: false`、可选 `copyableFields`）。 |
| 多指标 KPI 或句式展示 | `MetricCard` / `RecordTemplate` 绑定 `platform:MetricView`（`data.result`），在指标上声明 `sourceObjectTypes` 以支持写后自动刷新。 |
| 地址中携带视图状态 | 遵循[公开状态与 `deepLink` 规则](panel-authoring/recipes/url-parameters.md#公开状态与-deeplink-规则权威规则)。 |

在 `panel.html` 的 `<div id="app">` 中用 `<projection slot="name">` 放置成员，使用常规 HTML/CSS（`@container`、设计变量 `--page-gutter`、`--page-content-gap`、`--spacing-*`、`--sdk-border-color`）或 `<two-pane-layout>` 排版；`panel.mjs` 中调用 `mountPanel`、`usePanelContext`、`usePanelFormDraft` 及按需 `usePanelBack`；常见助手操作步骤写入 `recipes.md`。

显式选中的对象缺失或无权时原位提示；列表搜索、筛选、排序与分页保留选中项；关闭脏表单前先经确认。详见[可用性与窄容器](panel-authoring/recipes/availability-and-narrow-containers.md)与[投影输出](panel-authoring/recipes/projection-outputs.md)。

## 保护表单弹窗

单向绑定弹窗开关状态，用同一 `usePanelBack` 层处理取消与关闭，`@saved` 直接关闭；自定义底栏保存时表单设 `config.actions: "none"`：

```js
const draft = usePanelFormDraft("form");
const dialogBack = usePanelBack(() => dialogOpen.value, closeDialog, { forms: "form" });
async function beforeClose(done) {
  if (await dialogBack.back()) done();
}
const cancel = () => dialogBack.back();
```

```html
<sdk-dialog :model-value="dialogOpen" :before-close="beforeClose">
  <projection v-if="dialogOpen" slot="form" @saved="closeDialog"></projection>
  <template #footer>
    <sdk-button @click="cancel">{{ t('action.cancel') }}</sdk-button>
    <sdk-button type="primary" :disabled="!draft?.canSave" :loading="draft?.saving" @click="draft?.save()">
      {{ t('action.save') }}
    </sdk-button>
  </template>
</sdk-dialog>
```

要在不同弹窗里分别编辑同一属主表单的不同字段子集，为每个表单配置 `groups` 与 `unassignedFields: "omit"`，属主按 `submittedFields` 应用子集。

## 跨应用复用目录页与详情页

在目录页声明 `detailPath`、详情页声明 `catalogPath` 为 `external: true` 的标量字符串状态（附默认路径），跳转时读取该状态；各应用在 `panelUse.inputs` 中接入同级路径（如 `{ detailPath: { literal: "/applications/app-examples/detail" } }`），宿主会自动从 URL 移除已接线输入。

- 对话式新建：在目录页头放置 `ConversationEntry`，在 `recipes.md` 中指导助手 `present` 详情入口并传 `creating: true`（详情页声明 `creating` 且 `deepLink: false`）。
- 详情页 `detailMode` 默认 `"view"` 且 `deepLink: false` 时，用属主返回主键调用 `navigate(panelAddress(detailPath, { selected: primaryKey }))` 即可默认进入查看态；导航状态用声明输入传递，不要放进 `sessionStorage`。
- 可选对象引用层级用 `ObjectList`（`showHeader: false`、`fallbackToFirst: true`、`#cell-path`）；属主 `files` 读法与标量路径选择用 `ObjectTree`。
