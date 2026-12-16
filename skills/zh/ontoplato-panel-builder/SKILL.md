---
name: ontoplato-panel-builder
description: "编写并校验 OntoPlato 产品层的面板、投影与自定义域组件：选用 SDK 基础组件、定义投影与面板、生成脚手架并运行 panel check。"
compatibility: 需要 Node.js 24+。平台内自动使用宿主注入地址与凭据；平台外设置 ONTOMATO_URL 与 ONTOMATO_TK 或 ONTOMATO_API_KEY（或配置 application.yml）。
---

# 面板构建

本技能只负责**产品层界面元素的编写与校验**：选用 SDK 基础组件、登记自定义域组件、编写投影（`projections/*.json`）与面板（`panels/<id>/*`）、生成页面脚手架并运行 `panel check`。应用拆层、应用定义（`application.json`）、入口准入、预览与发布由 `ontoplato-app-builder` 负责；本体建模、问数查询、动作/指标视图/函数、流程与权限配置分别交由 `ontoplato-model-builder`、`ontoplato-query`、`ontoplato-capability-builder`、`ontoplato-workflow-admin` 与 `ontoplato-permission`。

## 常用命令

所有命令通过 `node <this-skill>/scripts/ontomato.mjs` 运行（连接方式见 [GUIDE.md](GUIDE.md#连接方式)）：

```text
sdk current                                                                # 查看当前 SDK 发行信息
sdk read docs/components.md                                                # 分组概览：每个面板可用组件一行
sdk read docs/components/<Name>.md                                         # 单个组件的完整数据、配置、插槽与事件
panel type <id> [--read <name>]                                            # 查看对象类型读法、参数、resultSchema 与操作
panel projections [--component <id>] [--object-type <typeId>] [--q <text>] # 查找可复用投影
panel scaffold <type> <new-dir>                                            # 生成目录页 + 详情页脚手架
panel check <dir>                                                          # 离线/在线校验源码、声明、样式与绑定
component list [--search <text>] [--offset <n>] [--limit <n>]              # 查询统一组件目录（四来源完整 componentId 与端口声明）
component read <id> | register <dir> [--revision <n>]                      # 读取或登记自定义域单件组件
```

选用组件时先通过 `component list`（或 SDK 文档）选定条目，**原样复制返回的完整 `componentId`**（如 `@ontomato/sdk:ObjectList`、`charts:Pie`、`domain-package:charts:Pie`、`domain-component:<uuid>`），不要手写来源前缀、域号、版本或摘要。没有 `sdk list`，也没有顶层 `read ObjectType`。`<sdk-*>` 无数据界面件与 `--sdk-*` 主题变量见 `sdk read docs/components/ui-primitives.md` 与 `sdk read docs/components/theme-tokens.md`；`sdk read docs/reference.md` 为完整 API 手册，按需查阅。

## 你想做什么 → 去哪看

按当前任务选择对应行，只读需要的参考或组件页：

| 你想做什么 | 去哪看 |
| --- | --- |
| 按用途浏览可用面板组件 | `sdk read docs/components.md`（再看 `sdk read docs/components/<Name>.md`） |
| 按组件或绑定对象类型查找可复用投影 | `panel projections [--component <componentId>] [--object-type <typeId>] [--q <text>]`（先全量过滤再分页） |
| 挑选起步页面版式（目录+详情、分栏编辑、弹窗编辑、应用外框） | [页面模板](references/templates/README.md) · [面板开发指南](references/panel-authoring/guide.md) |
| 把已有页面搬进产品层 | [把已有页面搬进产品层](references/migrate-existing-page.md)（拆应用清单见 `ontoplato-app-builder`） |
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
| 在报告预览提供下载 PDF、生成看板，或发自定义产物后续动作 | 在 `AgentArtifactPreview` 上针对 `sessionTarget` 声明 `downloadReportPdf` / `createReportDashboard`，或用对话投影 ref 的 `component.requestArtifactAction(message)`；无自定义 `#artifact-actions` 插槽时保留宿主默认动作 · [报告预览与后续动作](references/panel-authoring/recipes/conversation-workbench.md#conversation-result-actions) |
| 搭建含智能体/任务导航、`AgentPicker` 与产物预览的对话工作台 | [对话工作台](references/panel-authoring/recipes/conversation-workbench.md) · `sdk read docs/components/AgentArtifactPreview.md` |
| 处理窄容器、可用性门控与紧凑插槽投影 | [可用性与窄容器](references/panel-authoring/recipes/availability-and-narrow-containers.md) |
| 对照本地 SDK 发行包离线运行 `panel check` | [离线校验与 SDK 文档](references/panel-authoring/recipes/offline-check-and-sdk-docs.md) |
| 了解智能体读到的页面上下文，验证智能体能否操作页面 | [助手上下文](references/panel-authoring/recipes/assistant-context.md) · [运行时契约](references/panel-authoring/RUNTIME.md) |
| 查看面板/投影文件契约、自定义组件、管理页配方与产品层规范 | [技术指南](GUIDE.md) · [管理页配方](references/management-pages.md) · [产品层规范](references/standard.md) |
| 改造平台内置管理面板 | [平台页面改造](references/platform-development.md) |

## 检查查不出的，由作者守

`panel check` 会自动拦住结构错误、非法导入（仅允许 `vue` 与 `@ontomato/sdk/panel`，禁止直接 `fetch`/`XMLHttpRequest`/`EventSource`/`WebSocket`）、第三方 UI/样式违规（禁止 `el-*`、`v-loading`、`--el-*`、`element-plus`、`:deep`/`::v-deep`）以及声明绑定错误。通过检查不等于满足规范：写页面必须遵守的条文与正反例（读写走投影与操作、面板不做业务计算、按容器布局、打开不写、公开状态声明与组件复用顺序）唯一见[产品层规范](references/standard.md)第三节，由作者把关。

设计或打磨界面前请先阅读[应用设计指南](references/application-design.md)。
