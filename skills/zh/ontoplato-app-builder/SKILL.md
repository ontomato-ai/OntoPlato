---
name: ontoplato-app-builder
description: 使用 OntoPlato SDK 组装、检查、预览并发布面板应用。适用于新建面板应用或把已有页面迁入产品层。
compatibility: 需要 Node.js 24+。平台内自动使用宿主注入地址、凭据与挂载工作区；平台外设置 ONTOMATO_URL 与 ONTOMATO_TK 或 ONTOMATO_API_KEY（或配置 application.yml）。
---

# 应用构建

**应用 ID 必须以 `app-` 开头；应用路径和入口路径一律放在 `/applications/<app-id>/` 下。**

## OntoPlato 的三阶段构建与分工

OntoPlato 是本体驱动的平台。应用以产品层 Vue 面板（`panel.html`、`panel.mjs`、`panel.json`、可选 `panel.css` 与 `recipes.md`）组装而成，通过投影把官方 SDK 组件绑定到属主声明的读法、指标视图（MetricView）和动作（Action）。业务数据、计算与权限裁决始终留在各自拥有者处；同一份已登记面板在整页、嵌入其他面板和对话旁均可运行，并与页面助手共用同一套表单、操作与权限。

构建应用分三步：

1. **建立本体模型并导入数据** — 类、属性、关系与业务记录。
2. **配置能力、流程、智能体与权限** — 用指标承载带口径计算读、用动作与流程承载业务写、配置角色权限与智能体。
3. **组装并校验应用源码（本技能）** — 查询可用读法与操作（`panel type`），按两层 SDK 目录选型（`sdk read docs/components.md` → `sdk read docs/components/<Name>.md`），编写[应用源码目录](GUIDE.md#应用源码结构)并运行 `panel check`。

**其他技能分工：**

| 领域 | 对应技能 |
| --- | --- |
| 本体建模、数据映射与业务/测试数据导入 | `ontoplato-model-builder` |
| 编写动作（Action）或指标视图（MetricView） | `ontoplato-capability-builder`（也可通过本技能 [GUIDE.md](GUIDE.md) 的 `action save` → `action trial` → `action publish` 与 `metric-view generate` 完成） |
| 编排并发布多步业务流程与触发器 | `ontoplato-workflow-admin` |
| 配置组织、角色与菜单/接口/行列数据权限 | `ontoplato-permission` |
| 数据分析、委派取数与智能体配置 | `ontoplato-analyst`、`ontoplato-agent-builder` |

## 预览、发布与同步

完整应用（含 `application.json`）**不能**通过 CLI `panel register` 发布——对完整应用目录运行 `panel register` 会被直接拒绝（`panel register` 仅兼容旧单面板材料目录）。完整应用的发布按设计必须由人在页面上确认：

- **平台内运行**：会自动将 `work/` 中的改动生成源码提交；在应用构建器中选择该提交，通过页面已登记的**预览**、**发布**与**同步**操作完成验证与上线（详见[检查、预览与发布](references/panel-authoring/recipes/register-and-open.md)及 [GUIDE.md](GUIDE.md#检查预览与发布)）。按规范 2.4.2，智能体可发起发布或同步请求，由页面在用户确认后提交；修改已发布应用时一律走该流程。
- **平台外运行**：通过 CLI 完成发现（`panel type`）、脚手架（`panel scaffold`）与源码校验（`panel check` 零报错）即达到本技能在平台外的交付闭环；之后将已通过检查的应用源码目录交回应用构建器页面（导入或同步到工作区），由用户在页面预览并确认发布——**绝不绕过页面发布确认**。

## 常用命令

所有命令通过 `node <this-skill>/scripts/ontomato.mjs` 运行（`<this-skill>` 指本 `SKILL.md` 所在目录；平台内自动注入回调与工作区，平台外通过 `ONTOMATO_URL` + `ONTOMATO_TK`/`ONTOMATO_API_KEY` 或 `application.yml` 连接，详见 [GUIDE.md](GUIDE.md#连接与工作区)）：

```text
sdk current                                                                # 查看当前 SDK 发行信息
sdk read docs/components.md                                                # 分组概览：每个面板可用组件一行
sdk read docs/components/<Name>.md                                         # 单个组件的完整数据、配置、插槽与事件
panel type <id> [--read <name>]                                            # 查看对象类型读法、参数、resultSchema 与操作
panel projections [--component <id>] [--object-type <typeId>] [--q <text>] # 查找可复用投影
panel scaffold <type> <new-dir>                                            # 生成目录页 + 详情页脚手架
panel check <dir>                                                          # 离线/在线校验源码、声明、样式与绑定
```

没有 `sdk list`，也没有顶层 `read ObjectType`。`<sdk-*>` 无数据界面件与 `--sdk-*` 主题变量见 `sdk read docs/components/ui-primitives.md` 与 `sdk read docs/components/theme-tokens.md`；`sdk read docs/reference.md` 为完整 API 手册，按需查阅。

## 你想做什么 → 去哪看

按当前任务选择对应行，只读需要的参考或组件页：

| 你想做什么 | 去哪看 |
| --- | --- |
| 按用途浏览可用面板组件 | `sdk read docs/components.md`（再看 `sdk read docs/components/<Name>.md`） |
| 按组件或绑定对象类型查找可复用投影 | `panel projections [--component <componentId>] [--object-type <typeId>] [--q <text>]`（先全量过滤再分页） |
| 挑选起步页面版式（目录+详情、分栏编辑、弹窗编辑、应用外框） | [页面模板](references/templates/README.md) · [面板开发指南](references/panel-authoring/guide.md) |
| 把已有页面搬进产品层 | [把已有页面搬进产品层](references/migrate-existing-page.md) · [应用拆解指南](references/app-standard/guide.md) |
| 设计与打磨工作界面及平台视觉语言 | [应用设计指南](references/application-design.md) |
| 规划页面布局、`<page-header>`、分栏、按钮分工与容器响应 | [布局与页头](references/panel-authoring/recipes/layout-and-page-header.md) · `sdk read docs/components/PageHeader.md` · `TwoPaneLayout.md` |
| 使用 `<sdk-*>` 弹窗/抽屉、通知、主题变量与 CSS 外观复写 | [控件与护栏](references/panel-authoring/recipes/controls-and-guardrails.md) · `sdk read docs/components/ui-primitives.md` · `sdk read docs/components/theme-tokens.md` |
| 跨入口跳转、扁平 URL 参数与 `deepLink` 规则 | [扁平 URL 参数与 deepLink](references/panel-authoring/recipes/url-parameters.md) |
| 决定选用默认组件、CSS 复写、`config`、插槽还是自写组件 | [组件与面板职责及复用顺序](references/panel-authoring/recipes/component-vs-panel-responsibility.md) |
| 读取投影只读输出（`usePanelOutput`）或跨成员接线 | [投影输出](references/panel-authoring/recipes/projection-outputs.md) |
| 展示列表、表格、卡片网格、页签或分组拖拽网格 | `sdk read docs/components/ObjectList.md` · `sdk read docs/components/GroupedGrid.md` |
| 列表筛选、排序，或绑定读参数与组件事件 | [绑定读参数与事件](references/panel-authoring/recipes/bind-read-parameters-and-events.md) · `sdk read docs/components/ObjectList.md` |
| 自定义表格列插槽、行详情展开或行级操作 | [列表插槽与行操作](references/panel-authoring/recipes/list-slots-and-row-operations.md) · `sdk read docs/components/ObjectList.md` |
| 展示对象头部、摘要、类型化值、提示条或引用卡 | `sdk read docs/components/ObjectHeader.md` · `ObjectSummary.md` · `TypedValue.md` · `RecordTemplate.md` · `InfoBanner.md` · `ObjectRefCard.md` |
| 构建带保存/放弃保护的新建或编辑表单（`ObjectForm`、`usePanelFormDraft`） | [保存表单](references/panel-authoring/recipes/save-a-form.md) · `sdk read docs/components/ObjectForm.md` |
| 为客户对象类绑定编辑/新建动作（含无目标动作） | [客户对象表单与动作](references/panel-authoring/recipes/customer-object-forms-and-actions.md) · `sdk read docs/components/ObjectForm.md` |
| 触发业务操作按钮、批量动作或文件上传 | [调用属主操作](references/panel-authoring/recipes/invoke-owner-operations.md) · `sdk read docs/components/OperationButton.md` · `FileUploadControl.md` |
| 嵌入指标图表、KPI 卡、计数或单成员刷新 | [离线校验与 SDK 文档](references/panel-authoring/recipes/offline-check-and-sdk-docs.md) · `sdk read docs/components/MetricChart.md` · `MetricCard.md` · `ObjectCount.md` |
| 展示本体/自定义图谱并联动一跳关系 | [图谱与关系](references/panel-authoring/recipes/graph-and-relations.md) · `sdk read docs/components/InstanceGraph.md` · `RecordGraph.md` · `ObjectRelations.md` |
| 选择子记录或浏览文件树、正文与带注释代码 | [子记录](references/panel-authoring/recipes/child-records.md) · `sdk read docs/components/ObjectTree.md` · `ObjectTextReader.md` · `AnnotatedCode.md` |
| 放置官方 `AgentChat` 或对话入口，用样式与插槽定制呈现 | [对话入口](references/panel-authoring/recipes/conversation-entries.md) · `sdk read docs/components/ConversationEntry.md` · `sdk read docs/components/AgentChat.md` |
| 为回复提供 PDF、仪表盘、PPT 等后续动作 | 在 `AgentChat` 中设 `config.resultActions: true`，或用投影 ref 的 `component.requestArtifactAction(message)`；无自定义 `#artifact-actions` 插槽时保留宿主默认动作 · [会话结果动作](references/panel-authoring/recipes/conversation-workbench.md#conversation-result-actions) |
| 搭建含智能体/任务导航、`AgentPicker` 与产物预览的对话工作台 | [对话工作台](references/panel-authoring/recipes/conversation-workbench.md) · [选中智能体只读输出](GUIDE.md#面板与应用入口) · `sdk read docs/components/AgentArtifactPreview.md` |
| 处理窄容器、可用性门控与紧凑插槽投影 | [可用性与窄容器](references/panel-authoring/recipes/availability-and-narrow-containers.md) |
| 对照本地 SDK 发行包离线运行 `panel check` | [离线校验与 SDK 文档](references/panel-authoring/recipes/offline-check-and-sdk-docs.md) |
| 检查、预览并发布应用源码 | [检查、预览与发布](references/panel-authoring/recipes/register-and-open.md) · [应用源码结构](GUIDE.md#应用源码结构) |
| 排查空白面板、空列表或表单无法填写/保存 | [故障排查](references/panel-authoring/recipes/troubleshooting.md) |
| 了解页面助手上下文并验证助手可控性 | [助手上下文](references/panel-authoring/recipes/assistant-context.md) · [运行时契约](references/panel-authoring/RUNTIME.md) |
| 编写客户动作/指标视图、完整 CLI 契约或管理页配方 | [技术指南](GUIDE.md) · [管理页配方](references/management-pages.md) · [产品层规范](references/standard.md) |

## 作者必须遵守的判断规则

`panel check` 会自动拦住结构错误、非法导入（仅允许 `vue` 与 `@ontomato/sdk/panel`，禁止直接 `fetch`/`XMLHttpRequest`/`EventSource`/`WebSocket`）、第三方 UI/样式违规（禁止 `el-*`、`v-loading`、`--el-*`、`element-plus`、`:deep`/`::v-deep`）以及声明绑定错误。以下判断规则需由作者遵守：

1. **按容器布局。** 使用 `@container`、Flex 与 Grid 按容器宽高排版，绝不按浏览器窗口宽度写死或做固定视口高度减法；同一面板在整页、嵌入与对话旁都必须正常显示。每个 `<projection>` 外层都有平台的 `.sdk-panel-member` 包装器：成员需要撑满定高网格或 Flex 区域时，在面板 CSS 中显式约束该包装器。
2. **读走投影，改走已登记操作。** 绝不在面板 HTML 中自行渲染原始本体记录或直调业务接口。`<sdk-button>` 仅用于本地界面交互；业务写入必须调用已声明的成员操作，内联 `ObjectForm` 必须绑定操作或由同面板操作通过 `draft`/`operationDrafts` 引用其草稿；操作后的状态更新与跳转必须依据操作返回结果（绝不凭列表变化猜测成功或新 ID）。
3. **面板与基础组件不做业务计算与判断。** 业务计算、口径和阈值归指标视图、动作或平台内置读法；面板仅使用 `usePanelOutput` / `usePanelOutputs` 暴露的声明输出做接线、显隐/相等/为零判断或纯文字位填入，绝不拿已加载行数冒充有分页的 `total`。
4. **展示时不自动写数据。** 写入只发生在用户明确操作或智能体显式调用已登记 `page_action` 时。
5. **复用优先、样式归 CSS、行为数据归 `config`。** 严格遵循[组件与资产复用顺序](references/panel-authoring/recipes/component-vs-panel-responsibility.md#组件与资产复用顺序权威规则)选择组件、复写外观与扩展能力；为 `ObjectList` 每列显式配置 `labelKey`（并在 `content.messages` 补齐词条）。
6. **公开状态、`deepLink` 与人工专属操作。** 严格遵循[公开状态与 `deepLink` 规则](references/panel-authoring/recipes/url-parameters.md#公开状态与-deeplink-规则权威规则)区分视图恢复状态与弹窗/编辑态。按规范 2.4.2，本地文件选择上传与秘密字段/一次性秘密仅归人类操作人填写与接收，智能体既不读取也不代填。
7. **自定义组件契约。** 域组件不得直调业务接口，必须写清 `meaning`、数据端口、配置、输入、输出与操作声明。

设计或打磨应用前请先阅读[应用设计指南](references/application-design.md)。需要委派取数时使用 `ontoplato-analyst` 并遵循[智能体委派](GUIDE.md#智能体委派)。当 Action 需要启动或推进 Praxis 工作流时，使用 `query_runtime` 的 `praxis_*` 脚手架与平台注入的 `ONTOMATO_PRAXIS_URL` / `ONTOMATO_CALLER_TK`（绝不将 caller token 声明为业务参数、打印或暴露在面板中），写 Action 前先阅读 `ontoplato-workflow-admin` 技能的 `references/praxis-helpers.md`（精确函数签名以运行时 `helpers` 输出为准）。
