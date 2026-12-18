---
name: ontoplato-panel-builder
description: "搭建或调整业务页面与界面组件：列表、详情、新建/编辑表单、操作按钮、指标图表与看板卡片、关系图谱、对话入口等，优先复用现成组件，必要时写自定义组件或打包上架，并在交付前校验页面。整个应用的入口、谁能进、预览与发布用 ontoplato-app-builder，页面背后的数据模型、指标与动作分别用 ontoplato-model-builder、ontoplato-capability-builder。"
compatibility: 需要 Node.js 24+。平台内自动使用宿主注入地址与凭据；平台外设置 ONTOMATO_URL 与 ONTOMATO_TK 或 ONTOMATO_API_KEY（或配置 application.yml）。
---

# 面板构建

本技能只负责**产品层界面元素的编写与校验**：选用 SDK 基础组件、登记自定义域组件、编写投影（`projections/*.json`）与面板（`panels/<id>/*`）、生成页面脚手架并运行 `panel check`。应用拆层、应用定义（`application.json`）、入口准入、预览与发布由 `ontoplato-app-builder` 负责；本体建模、问数查询、动作/指标视图/函数、流程与权限配置分别交由 `ontoplato-model-builder`、`ontoplato-query`、`ontoplato-capability-builder`、`ontoplato-workflow-admin` 与 `ontoplato-permission`。

## 从主要操作选择界面

从用户要完成的操作倒推界面。先找已有面板和投影，列表负责定位，详情解释当前对象，表单收集这次变更。只改布局或文字时沿用现有数据和操作。新页面先选组件，再从当前 SDK 查它接受的数据、配置和事件。设计或调整布局时读[应用设计指南](references/application-design.md)。

先按[面板与投影源码文件](GUIDE.md#面板与投影源码文件)组织文件。样式和交互分别放在面板目录的 `panel.css` 与 `panel.mjs`。用 `sdk read` 读取当前版本的组件文档，`sdk current` 返回的浏览器路径不能当作工作区目录。直接运行 `panel check <应用根目录>`，按报错修正，无需翻查校验器源码。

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
| 在对话结果预览提供下载 PDF、钉到看板，或发自定义产物后续动作 | 在 `AgentArtifactPreview` 上针对 `sessionTarget` 声明 `downloadReportPdf`，并声明无目标的 `pinToBoard`（`personalBoards.pin`），或用对话投影 ref 的 `component.requestArtifactAction(message)`；无自定义 `#artifact-actions` 插槽时保留宿主默认动作 · [报告预览与后续动作](references/panel-authoring/recipes/conversation-workbench.md#conversation-result-actions) |
| 修改用户选了「用智能体编辑看板」的个人看板（`/home?board=<panelId>`） | 读宿主随这条消息附上的看板源码文件（普通消息不附带），改后运行 `panel check`，输出 `.board.json` 候选稿交用户预览并确认保存；不直接读写个人看板 · [修改个人看板](references/panel-authoring/recipes/personal-board-editing.md) |
| 搭建含智能体/任务导航、`AgentPicker` 与产物预览的对话工作台 | [对话工作台](references/panel-authoring/recipes/conversation-workbench.md) · `sdk read docs/components/AgentArtifactPreview.md` |
| 处理窄容器、可用性门控与紧凑插槽投影 | [可用性与窄容器](references/panel-authoring/recipes/availability-and-narrow-containers.md) |
| 对照本地 SDK 发行包离线运行 `panel check` | [离线校验与 SDK 文档](references/panel-authoring/recipes/offline-check-and-sdk-docs.md) |
| 了解智能体读到的页面上下文，验证智能体能否操作页面 | [助手上下文](references/panel-authoring/recipes/assistant-context.md) · [运行时契约](references/panel-authoring/RUNTIME.md) |
| 查看面板/投影文件契约、自定义组件、管理页配方与产品层规范 | [技术指南](GUIDE.md) · [管理页配方](references/management-pages.md) · [产品层规范](references/standard.md) |
| 改造平台内置管理面板 | [平台页面改造](references/platform-development.md) |

## 上架到市场

用户要把组件分享给别的域或部署时，组件要做成组件包才能上架；单独登记的域单件组件（`domain-component:<uuid>`）不能进市场。打包、校验与提交的步骤以产品文档《制作与提交市场包》为准：同目录装有 `ontoplato-product-guide` 时（平台内的应用构建智能体总带着它）读 `<this-skill>/../ontoplato-product-guide/references/docs/capabilities/market-packages.md`，否则读目标版本源码的 `docs/zh/capabilities/market-packages.md`。这里只写组件包特有的判断：

- **先离线校验**：上架前用 `panel check --component-package <dir>`（平台共享）或 `--domain-component-package <dir>`（本域）核对组件包，再交给 `market-cli`。
- **版本对齐**：组件包 `package.json` 的 `version` 必须与市场版本相同，改动后两处一起升，已发布的版本不能覆写。
- **`provides`**：只写包内声明、希望对外提供的组件 ID；组件包不能声明输入。
- **安装位置由安装的人选**：同一个包可装成平台共享包（超管在 **超管控制台 → 市场**）或本域组件包（**应用广场 → 市场**），面板里的组件 ID 前缀随之不同，引用时仍从 `component list` 原样复制。
- **完成依据**：`market-cli stage` 退出码为 0 并列出该包；在测试实例用生成的包 **从文件安装** 后，`component list` 能查到包内组件。提交到来源的，交付拉取请求链接，并说明合入、发布之前市场目录里还看不到。

## 对用户说明与卡点

向用户讲页面上能看到什么、能做哪些操作、数据来自哪些业务对象或指标、改动保存在哪里，以及还要经应用构建预览和发布才能被别人使用。不提投影、`panelUses`、`componentId`、`panel.json`、`resultSchema`、`governed_product_object` 或内部编号，用户明确问技术细节时再给。

办不成时先交代已完成的部分，再按命令输出、`panel check` 报错或接口返回的 HTTP 状态、`code`、`message`、`params` 分流，不猜，也不转贴 `detail`、HTML 或堆栈：

- **类型目录里找不到需要的数据或操作**：不要手写绑定，先看类型表返回的提示。有 `customerTypesUnavailable`（输出 “Customer type catalogue is unavailable”）表示读取本域业务对象目录时未通过认证（401）或无权读取（403），不要说成缺业务模型：按返回的 `reason` 判断是登录凭据失效（请重新登录或检查凭据）还是权限不足（按下条权限被拒处理）；`reason` 未写明具体原因时，如实说明当前无法读取业务对象目录，不猜测。动作没有列出或 `panel check` 报 `not declared in the type table` 时，先查 `unavailableActions`（输出 “Action … is unavailable”）：列在其中表示动作的函数缺失或定义不合法，转 `ontoplato-capability-builder` 修正后重新发布。不在其中时，再用 `ontoplato-capability-builder` 核对动作已发布；已发布仍不列出，才是当前身份没有执行权（`panel type` 只列当前身份有执行权的动作），请本域管理员把执行权授给使用页面的角色（`ontoplato-permission`）。目录可读且无上述提示，却仍没有需要的业务对象或读法，属于模型或指标缺口，转 `ontoplato-model-builder` 或 `ontoplato-capability-builder`。
- **权限不足（403）**：按结构化 403 报出缺失的权限名称，并按 `ontoplato-permission`「看懂被拒并指路」区分找对象作者还是本域管理员。
- **现成组件做不到想要的效果**：依次尝试官方组件、已安装组件包、样式复写、`config` 与插槽，仍不行再登记自定义域组件；这些都是现有扩展方式，不算平台缺口。核对 SDK 组件目录与 `ontoplato-product-guide` 后确认需要平台改动，才用 `ontoplato-feedback` 按本轮情况草拟反馈，经用户确认后提交。
- 5xx、超时、凭据过期或参数错误只说明本次没成功，修正后重试，不说成平台不支持。

## 交付前检查

读数据用声明的投影，写入用登记的操作，打开页面不写业务数据。业务计算留在能力层，按钮可见性不能代替服务端授权。具体规则和正反例见[产品层规范](references/standard.md)。

用 `panel check` 核对目标目录的结构、导入与绑定，按它指出的位置修正。预览时从用户实际入口走到关键操作，检查目标对象、反馈和容器宽度。需要正式写入才能验证的部分单独说明，不在预览里触发。
