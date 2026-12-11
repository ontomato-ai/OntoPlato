# 双入口目录 → 单行 `<page-header>` 详情 + 居中新建弹窗

多列目录配全宽详情的管理应用起手模板。“目录 → 详情”的写法以本文为准。模板绑定平台类型 `platform:AgentDefinition`。

- **目录入口（`panels/template-two-entry-catalog/`）**：出现在应用菜单中。`<page-header>` 右上放主按钮“+ 新建…”。全宽 `ObjectList` 在行点击（`@choose`）时用 `navigate(panelAddress(DETAIL_PATH, { selected: item.primaryKey }))` 跳到详情入口。新建按钮把公开状态 `creating`（不写入地址）设为 `true`，打开居中 `<sdk-dialog>`；弹窗用 `v-if="creating"` 挂载 `createForm`（`config.actions: "create-only"`），只放必填字段（此处为 `/name`）。表单的 `@saved` 带回属主 `created` 回执里的主键：关闭弹窗，有主键时打开新对象的详情。
- **详情入口（`panels/template-two-entry-detail/`）**：设 `inMenu: false`，不出现在菜单中。从目录跳入或用直接链接 `?selected=<主键>` 打开，窄宽度下同样直接打开。单行 `<page-header>` 放返回、标题，以及接 `usePanelFormDraft("form")` 的放弃与保存；下方两张等高卡片组成两列 `@container` 网格，宽度低于 `850px` 时折成一列。返回调用 `navigateBack(CATALOG_PATH)`：宿主先确认未保存的修改，再回到站内上一页（直接打开时回到 `CATALOG_PATH`），目录保留原状态并刷新列表。记录缺失或无权读取时在原位显示；记录就绪后才挂载表单。

两个入口都写 `names`。详情页设 `inMenu: false` 并声明 `detailOf: "template-two-entry-catalog-use"`，权限跟着目录入口走，首次发布的 `initialOpenEntryIds` 只列目录入口；入口与准入规则见[应用源码结构](../../../GUIDE.md#应用源码结构)。

关闭弹窗、返回和 Escape 都先确认脏表单。关闭或不可用的表单与操作用 `v-if` 卸载；只有仅被隐藏、需要保持挂载时才用 `v-show`（如下文第 3 步）。

对话新建：目录面板的 `recipes.md` 让助手对目录入口 `present` 并带 `creating: true`，再对 `createForm` 调用 `fill_form`。要从页面发起这段对话，在目录页头放 `ConversationEntry`（见[对话入口](../../panel-authoring/recipes/conversation-entries.md)）。

## 检查应用源码

```sh
template="<this-skill>/references/templates/two-entry-catalog-detail"
node <this-skill>/scripts/ontomato.mjs panel check "$template"
```

在应用构建器发布后，打开 `/applications/app-template-two-entry/catalog`。

## 改绑客户本体类或其他平台类型

1. 用 `node <this-skill>/scripts/ontomato.mjs panel type <type-id>` 核对类型。
   - 客户本体类（如 `Student`）：绑定 `panel type <class>` 列出的通用读法 `query`、`record`、`form`、`createForm`，编辑绑定对象目标写 `Action`，新建绑定顶层无目标 `Action`（`target: { source: "none" }`）。见[客户对象表单与动作](../../panel-authoring/recipes/customer-object-forms-and-actions.md)。
   - 平台类型（如 `platform:Relationship`）：绑定其内置读法与操作。
2. 在目录 `list` 成员引用的投影里补 `config.columns`（可选 `valueMap` / `rowActions`）。
3. 加删除按钮：
   - 在 `projections/` 新增 `@ontomato/sdk:OperationButton` 投影：对象输入 `target`；`operations` 下绑定属主的删除操作，`target: { input: "target" }`；`config: { operation: "<该操作的本地名>", hideWhenUnavailable: true }`。
   - 在详情 `panel.json` 中新增成员 `remove`：`target: { projectionId: "<该投影 ID>" }`，`inputs: { target: { state: "selected" } }`。
   - 在详情 `panel.mjs` 中新增 `onDeleted(outcome)`：`outcome?.kind === "success"` 时调用 `navigateBack(CATALOG_PATH)`，并从 `setup` 返回。
   - 在 `<template #actions>` 中放 `<projection v-show="selectedKey && ready" slot="remove" @done="onDeleted">`。删除成功后，平台会清空持有该对象的 `selected` 状态，因此用 `v-show` 让按钮保持挂载，直到 `@done` 完成跳转。当前模式下无效的操作用 `v-if` 卸载，或用 `usePanelOperation(..., { available })` 控制。
4. 按应用 ID 修改各 ID、`CATALOG_PATH` / `DETAIL_PATH` 与 `application.json`。

在其他应用中复用这对入口，见[跨应用复用目录页与详情页](../../management-pages.md#跨应用复用目录页与详情页)。
