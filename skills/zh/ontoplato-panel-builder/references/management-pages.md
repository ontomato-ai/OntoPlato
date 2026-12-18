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

生成目录包含根 `application.json`、`panels/` 下的目录与详情面板以及 `projections/` 下的投影定义。运行 `panel check ./agents-panel` 检查读法与列，在应用构建器中发布后按 `entry` 返回路径打开。

用 `panel type <type-id>` 核对读法与操作：
- **客户本体类**（如 `Student`、`Order`）：列出平台通用读法（`query`、`record`、`form`、`createForm`）、目标动作以及 `affects` 包含该类的顶层无目标动作（`targetlessOperations`，`target: { source: "none" }`、`callTarget: null`）；运行 `panel type --all` 查看全部顶层无目标动作。
- **`platform:*` 类型**（如 `platform:Relationship`、`platform:Application`）：列出平台内置读法与管理操作。

`panel scaffold` 只为带 `form.save` 操作的平台类型生成详情编辑表单：类型另有 `createForm` 读法时，目录页同时生成新建弹窗；有多个 `form.save` 时用 `--operation <id>` 选一个。客户本体类只生成只读的目录与详情，编辑与新建表单按[客户对象表单与动作](panel-authoring/recipes/customer-object-forms-and-actions.md)补写。`--operation <id>` 还可把无需填写参数的单记录写操作加成详情 `<page-header #actions>` 中的 `OperationButton`，`--batch <id>` 为勾选行加批量操作按钮，两者都可重复传。

## 常见效果与接线

下表的端口指组件页（`sdk read docs/components/<Name>.md`）列出的输入输出：在投影文件 `inputs`/`outputs` 声明，在面板放置处接公开状态，写法见 [FIELDS.md](panel-authoring/FIELDS.md#ports)。

| 效果 | 写法 |
| --- | --- |
| 列表搜索 | 服务端搜索将 `data.rows` 绑到带 `search` 参数的读法；完整未分页 `panelRecordList` 本地搜索设 `config.searchable: true`。 |
| 共享搜索词或写入地址 | 列表投影声明 `search` 输出端口，放置处把它接到一个标量公开状态（`deepLink: true`），再把同一状态接给其他读法带 `search` 参数的成员。 |
| 带计数的状态页签 | `SegmentedControl` 绑 `data.counts`，把它的 `value` 端口接到一个状态字段；列表读法的 `status` 参数从同一字段取。 |
| 页头/工具栏显示条数 | 读取 `usePanelOutput("list", "total")`（严格用属主返回总数，缺时为 `null`，绝不拿 `0` 或 `rows.length` 冒充）、`loadedCount`（当前页/批行数）或 `filteredCount`（仅完整未分页列表的本地匹配数）。 |
| 分页 | `ObjectList.data.rows` 绑定分页读法（`panelRecordQuery`），按需配置 `config.pageSize` 与 `config.pagination`（`"pages"` 或 `"cursor"`）。 |
| 客户类服务端字段筛选与排序 | 见[绑定读参数与组件事件](panel-authoring/recipes/bind-read-parameters-and-events.md)中客户类列表的筛选与排序。 |
| 页签条、动态列与 CSV 导出 | `ObjectList` 设 `config.layout: "tabs"`（配 `#tabs-extra`）呈水平页签；`dynamicColumns: true` 从属主 `fieldLabels`/`fields` 推导列；`showColumnToggle: true` 支持列显隐；`exportable: true` 导出当前页 CSV。 |
| 分组拖拽网格（如个人看板的分组卡片） | 使用 `GroupedGrid`（`data.rows` 与可选父级 `data.record` + `groupsField`）、`#item` 插槽、显式 `{ type, operation, target: "row" }` 行操作，并用 `<projection ref>.refresh()` 原位刷新单个子成员。 |
| 内联对话入口页 | `ConversationEntry` 投影设 `config.presentation: "inline"`，并在该入口的 `panelUses` 中设 `"pageComposer": "none"` 隐藏底部悬浮输入框。 |
| 弹窗选择添加项 | 使用 `PickerDialog` 绑 `data.options` 或 `data.rows` ，`open`、`selected` 端口接到两个公开状态（均不写入地址），确认时调用已登记面板操作或写入表单字段，额外控件放 `#extra`（详见[控件与护栏](panel-authoring/recipes/controls-and-guardrails.md#用-pickerdialog-弹窗选择添加项)）。 |
| 客户对象类表单与动作 | 详见[客户对象表单与动作](panel-authoring/recipes/customer-object-forms-and-actions.md)（字段接线、无目标动作与清空语义）。 |
| 页头单个业务操作 | `OperationButton` 投影绑定操作，`target` 取输入 `selected`（放置处接选中状态），可选 `config.hideWhenUnavailable: true`，放入 `<page-header #actions>`。 |
| 批量操作 | 用 `panel type <type-id>` 确认操作声明 `batch: true`，把列表的 `checked` 端口接到一个对象列表状态，按钮操作的 `target` 取同一状态；按钮放 `#batch-actions`。 |
| 分栏/卡片内详情头 | 使用 `ObjectHeader`（读取 `data.record` 与 `operations` 的目标都取输入 `selected`，放置处接选中状态），用 `usePanelOutput("header", "label" \| "status" \| "errorMessage")` 及属主声明的标量输出读取其状态；配合 `ObjectSummary`（`config.showTitle: false`、可选 `copyableFields`）。 |
| 多指标 KPI 或句式展示 | `MetricCard` / `RecordTemplate` 绑定 `platform:MetricView`（`data.result`）；来源对象类由平台按指标的代码解释得出，写入后自动刷新，无需声明。 |
| 地址中携带视图状态 | 遵循[公开状态与 `deepLink` 规则](panel-authoring/recipes/url-parameters.md#公开状态与-deeplink-规则权威规则)。 |

在 `panel.html` 的 `<div id="app">` 中用 `<projection slot="name">` 放置成员，使用常规 HTML/CSS（`@container`、设计变量 `--page-gutter`、`--page-content-gap`、`--spacing-*`、`--sdk-border-color`）或 `<two-pane-layout>` 排版；`panel.mjs` 中调用 `mountPanel`、`usePanelContext`、`usePanelFormDraft` 及按需 `usePanelBack`；常见助手操作步骤写入 `recipes.md`。

显式选中的对象缺失或无权时原位提示；列表搜索、筛选、排序与分页保留选中项；关闭脏表单前先经确认。详见[可用性与窄容器](panel-authoring/recipes/availability-and-narrow-containers.md)与[投影输出](panel-authoring/recipes/projection-outputs.md)。

## 保护表单弹窗

表单放在弹窗里时，按[表格与弹窗编辑模板](templates/table-inline-modal-edit/README.md)的 `panel.html` 与 `panel.mjs` 写：取消、关闭与返回走同一 `usePanelBack` 层（接口见 [RUNTIME](panel-authoring/RUNTIME.md#usepanelback)），底栏自带保存时表单设 `config.actions: "none"`。

## 跨应用复用目录页与详情页

面板不写死同级入口地址：目录页声明 `detailPath`、详情页声明 `catalogPath` 为 `external: true` 字符串状态（`"default": ""`），由各应用的 `panelUse.inputs` 传入对应路径（宿主自动从 URL 移除已接线输入）。详情写法见[双入口目录与详情模板](templates/two-entry-catalog-detail/README.md)。

## 修改用户的个人看板

用户在个人工作台的看板页签（`/home?board=<panelId>`）上选了「用智能体编辑看板」并要求改该看板时，不要把它当成管理页去登记或用 `panels.save` 保存：个人看板只能由用户本人确认保存。读宿主随这条消息附上的 `inputs/personal-board-<panelId>-r<revision>.source.json`（普通消息不会附带），改后运行 `panel check`，输出 `outputs/boards/<名称>.board.json`（即 `personalBoards.savePanel` 入参），请用户在结果上「预览并确认保存」。完整步骤与示例见[修改个人看板](panel-authoring/recipes/personal-board-editing.md)。
