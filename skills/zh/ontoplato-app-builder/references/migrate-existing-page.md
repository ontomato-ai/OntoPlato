# 把已经写好的页面搬进产品层

手里已经有一张现成页面（例如旧业务系统页面、前端原型或独立 Vue 页面），要把它搬进 OntoPlato 产品层变成标准面板应用时，按这篇指南一步步做。

核心目标只有一条：**搬完以后，人能看到的内容、能做的操作不丢，同时智能体能用同一份表单、同一个按钮、同一个接口、同一份权限操作这张页面。**

---

## 1. 原页面在这件事里是什么

原页面是**做成什么样的依据**，不是拿来直接复制粘贴的源代码。

动手写代码之前，先把原页面翻成两张清单（搬完后逐项打钩验收）：

1. **可见业务内容清单**：页面上每一块展示给人的业务数据是什么（列表有哪些列、汇总数字有哪些、详情有哪些卡片/字段、图表画什么、不同角色看得到/看不到什么）。
2. **可执行操作清单**：人在页面上能点的每一个动作是什么（筛选、切页签、跳详情、新建、编辑保存、删除、审批、批量操作等，以及哪些需要确认）。

> 只搬原页面现在真在用的内容和操作，不为将来提前补功能，也不丢掉原页面已有的关键操作。

---

## 2. 哪些能搬，哪些不能照搬

能直接搬的只有两类：排布结构（两栏卡片、工具条、页头位置、弹窗骨架），用标准 HTML、Flex/Grid、`@container` 和平台设计变量（`--sdk-*`、`--spacing-*`、`--page-gutter`、`--page-content-gap`）重排；静态文案、分组标题、说明提示和纯样式，直接留在 `panel.html`（多语言放 `panel.json` 的 `content.messages`），不登记投影。

原页面里直接请求业务接口、在前端求和计数或下业务结论、手画表格/卡片/表单读记录字段、使用第三方界面库（`el-*`、`--el-*`、`v-loading`、`element-plus`）的部分都不能照搬，逐条按[规范](standard.md) 3.1 改写：读写走投影与已登记操作，业务计算归能力层，数据由官方基础组件（`ObjectList`、`ObjectSummary`、`ObjectForm`、`ObjectHeader`、`ObjectRefCard`、`MetricCard`、`RecordTemplate`、`RecordGraph` 等）呈现，无数据界面件换成 `<page-header>`、`<sdk-*>`、`v-sdk-*`、`--sdk-*`。

---

## 3. 清单里的每一项如何落到产品层

先把可见内容和操作清单逐项映射到产品层与能力层，再运行 `node <this-skill>/scripts/ontomato.mjs panel type <类型ID>` 核对平台和本体里已有的读法与操作：

| 原页面上的东西 | 落到产品层的哪里 |
| --- | --- |
| **列表、详情、表单（客户业务类，如 `Student`、`Order`）** | 投影绑定平台通用读法：`query`（分页列表）、`record`（单条详情）、`form`（编辑表单）、`createForm`（新建表单）。组件目录里的 `bindsElement` 只表示适用类型，实际绑定必须经由声明的读法或操作。 |
| **平台对象（如 `platform:Relationship`、`platform:Application`）** | 投影绑定平台内置读法与管理操作。 |
| **带口径的统计数、汇总句、状态判断结论** | 能力层建指标 `MetricView`（读；来源对象类由平台按代码解释得出，写后自动刷新）或动作 `Action`（写）。组件只按规范 3.1 第 4 条格式化：`RecordTemplate` 固定句式、精确匹配的 `valueMap`，或在完整未分页列表上做本地文字匹配（`filteredCount`）；分页列表的总数一律用属主返回的 `total`。 |
| **编辑保存、删除、审批、新建、全局批量动作** | 绑定能力层已发布的 `Action` 或平台内置操作。编辑动作必须接收所有要让人编辑的属性（同名直连、`{ "formField": "/pointer" }` 或 `{ "formFields": { "k": "/pointer" } }`；不接收的属性只读）。新建与全局操作用无目标动作（`target: { source: "none" }`，在 `panel type <类型ID>` 的 `targetlessOperations` 或 `panel type --all` 中列出）。写法见[客户对象表单与动作](panel-authoring/recipes/customer-object-forms-and-actions.md)。 |
| **原页面要的能力在本体里还没有** | 由业务/能力拥有者在能力层补读法、指标、表单字段或动作；不要在面板脚本里绕路拼接或前端兜底。 |

客户类表单与无目标动作的当前能力边界见[客户对象表单与动作](panel-authoring/recipes/customer-object-forms-and-actions.md)第 1、3、4 节，设计搬迁方案前先看。

---

## 4. 状态归哪里：公开状态、`deepLink` 与 Vue 私有状态

公开状态、`deepLink: true` 与禁止写入地址的弹窗/编辑态分工，遵循[扁平 URL 参数与 `deepLink` 规则](panel-authoring/recipes/url-parameters.md#公开状态与-deeplink-规则权威规则)。

> 面板要用投影算好的只读信号（如选中的名称、列表 `total` / `loadedCount` / `filteredCount`、表单 `dirty`、属主声明的具名标量输出）时，用 `usePanelOutput(member, name)` 读取，不要建成可写公开状态。判断“有没有、是不是、是否为零”来控制 `v-if` 显隐，不属于业务计算。

---

## 5. 选组件与调外观的顺序

搬迁每块界面时，严格遵循[组件与资产复用顺序](panel-authoring/recipes/component-vs-panel-responsibility.md#组件与资产复用顺序权威规则)（默认外观 → 面板 CSS/主题变量复写 → `config` → 官方 Vue 插槽 → 域组件最后手段）；常见 CSS 外观复写示例见[控件与护栏](panel-authoring/recipes/controls-and-guardrails.md#用面板-css-覆盖官方组件外观)。

---

## 6. 按钮分工：什么时候直接写，什么时候放投影

按[规范](standard.md) 3.1 第 2 条分三类落地：

1. **纯页面交互按钮**：直接写 `<sdk-button>`，不登记投影。
2. **直接发起业务修改的按钮**：放 `OperationButton` 投影，或在 `ObjectList` 的 `config.rowActions`、`ObjectHeader` 的 `operations` 中声明。
3. **表单的保存与放弃**：用 `ObjectForm` 自带操作栏（`config.actions: "footer" | "create-only"`），或用 `usePanelFormDraft("form")` 接到 `<page-header :draft="formDraft">`。别的成员上的写操作要提交某张表单正在填的内容时，在该成员放置处写 `"operationDrafts": { "<操作>": { "slot": "<表单成员>" } }`。

---

## 7. 搬进来挂在哪里：入口、准入与外框

- **应用入口（`application.json`）**：应用 ID 以 `app-` 开头，入口路径在 `/applications/<app-id>/` 下。每个入口都写 `names`，不进菜单的详情页设 `inMenu: false` 并声明 `detailOf` 指向同应用内的所属列表入口；入口字段、菜单与准入按[应用源码结构](../GUIDE.md#应用源码结构)写，首次发布的 `initialOpenEntryIds` 只列可独立授予的目录/列表入口。入口之间跳转用 `@ontomato/sdk/panel` 的 `panelAddress(DETAIL_PATH, { selected: ref.primaryKey })` 生成扁平参数地址。
- **外框面板**：不自写外框时，平台自动套用通用外框面板渲染应用菜单；只有多个入口需要共享外框级上下文（如全局“当前学期”切换）时，才自写应用外框面板，外框里标 `deepLink: true` 的状态会自动以 `frame.<name>` 形式出现在 URL 中。对话旁打开时不画外框，直接显示入口面板。

---

## 8. 怎么确认搬对了

按下面五步逐项核验，全部通过才算搬完：

1. **静态检查通过**：运行 `node <this-skill>/scripts/ontomato.mjs panel check <应用源目录>`，无结构错误、无第三方组件/样式违规、无直调接口报错、无未解析引用。
2. **预览与发布**：按[检查、预览与发布](../GUIDE.md#检查预览与发布)预览并发布，发布后打开目标入口。
3. **逐项对照原页面清单**：拿着第 1 步列的“可见业务内容清单”和“可执行操作清单”，逐条验证在真实数据下都能看到、都能点通、且无权限时会被拥有者正确拒绝或隐藏。
4. **双宽度检查**：同时在**整页宽度**和**对话旁窄宽度**下查看，确认无横向溢出、两栏自动折叠、弹窗可滚动、没有多余空白。
5. **对话旁实测助手**：让助手读出当前页面状态、跳到另一条记录或入口、切换页签/筛选或打开新建弹窗、用 `fill_form` 填表但不保存、经 `page_action` 发起保存或删除，逐项核对结果与人在页面上操作一致。

---

## 9. 常见错法速查表

规范 3.1 正反例已列的错法不再重复。搬页时另需注意：

| 常见错法 | 为什么不行 | 正确做法 |
| --- | --- | --- |
| 把整行记录传进单元格插槽自己画，或在插槽模板里算数 | 破坏行数据边界，无法复用与审计 | `ObjectList` 插槽只收当前列 `value` / `displayText` / `tone`，只做展示；需要行详情另放嵌套投影接 `:inputs="{ target: ref }"`（见[列表插槽与行操作](panel-authoring/recipes/list-slots-and-row-operations.md)） |
| 给列表未绑定可写公开选中状态（或绑固定字面量）却指望整行可点选 | 选中态不可写时列表禁止私有选中 | 列表投影声明 `outputs.selected`（对象类型），放置处接到可写公开状态：`outputs: { selected: { state: "selected" } }`；或用 `@choose` 跳转到详情入口 |

---

## 10. 示例：学员名册与维护

原页面是一张旧 Vue 业务页：学员名册、待审统计、详情编辑、新建弹窗和删除。它直接请求业务接口，在前端数待审人数并拼句，用 `el-table` 手画表格并按 `pendingDays > 3` 标红，新建弹窗和状态筛选只放在 Vue 私有状态里，保存时直接提交接口。

以[左列表与详情编辑模板](templates/list-detail-edit/README.md)为起点。选中学员、搜索词和编辑模式放在公开状态里，地址只恢复选中学员和搜索词。列表和详情读法归学员类，新增与保存接到它的具名动作。学员找不到或无权读取时，由详情头部原位显示原因；切换学员或新建前先确认未保存的修改。

待审数用属主定义口径的指标投影显示。删除如需加入页面，用 `OperationButton`（见[调用属主操作](panel-authoring/recipes/invoke-owner-operations.md)）绑定本域的删除动作和选中学员。写入成功后，平台按操作声明的影响自动重读受影响的列表和指标。
