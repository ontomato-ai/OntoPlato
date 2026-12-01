---
name: ontoplato-app-builder
description: "用 Ontomato SDK 组装、检查和登记面板应用。适用于新建面板或把已经写好的页面搬进产品层。"
---

# 应用构建

**应用 ID 必须以 `app-` 开头；应用路径和入口路径一律放在 `/applications/<app-id>/` 下。**

以下命令均通过 `node "$SKILL/scripts/ontomato.mjs"` 运行：

```text
sdk current
sdk read docs/components.md
panel type <id> [--read <name>]
panel check <dir>
panel register <dir>
```

查看当前 SDK 发行信息用 `sdk current`，查看对象类型与读法/字段用 `panel type`；没有 `sdk list`，也没有顶层 `read ObjectType`。

运行 `panel scaffold <type> <新目录>` 会生成独立的 `catalog/`（目录页）和 `detail/`（详情页）两份面板；分别 `panel check` 通过后，先登记目录页、再登记详情页即可建出应用。

## 写页面必须遵守的

**由作者遵守的（规范第三部分，机器查不了或需人工判定）**

写面板：

1. **按容器布局。** 面板必须按所在容器的宽度和高度布局（使用 `@container`、Flex/Grid），不得按浏览器窗口宽度写死或用窗口高度减固定值。同一份代码放在整页、嵌入其他面板、对话旁三种位置都必须能正常工作。容器没有确定高度时按内容撑高；有确定高度时可按内容撑高由外层滚动，或占满容器由局部滚动。
2. **读走投影，改走已登记操作。** 面板不得直接请求业务接口。发起业务修改的按钮，必须调用本面板某个投影成员已绑定的具名操作；只处理页面交互的按钮（打开弹层、返回、跳转、放弃未保存草稿）直接写成普通 `<sdk-button>` 或组件按钮。
   - 按钮画在页头、表格插槽还是表单里，调用的都是同一份绑定；目标和参数来源须可追溯。
   - 每个内联 `ObjectForm`（包括 `config.actions: "none"` 的只读表单）都必须绑定操作，或由同面板其他操作通过 `draft` / `operationDrafts` 引用其草稿。
   - 保存绑定在表单投影上时提交该表单实时草稿；其他成员上的操作需要提交某份表单草稿时，必须在声明里显式指明 `draft: "<表单成员名>"`。
   - 操作完成后更新状态或跳转，必须以操作的成功结果为依据；后续需要新对象标识（如新建后跳详情）的，由操作拥有者声明并返回。严禁从列表变化推断成功或猜测新对象标识。
3. **面板不得自行渲染本体数据。** 业务数据由基础组件按投影声明呈现，从投影的读绑定和显示配置必须查得到显示的是哪个结果、哪个字段或哪个对象。
   - 例外一：尚未保存的编辑内容（表单、画布、向导里的草稿）不属于本体数据，可通过组件声明的草稿输出读取，用于实时预览。
   - 例外二：投影已声明的只读输出可填入标题、页签等只接收文字的位置（见第 5 条）。
   - 不显示本体数据的静态内容和只切换本页显示的控件，直接写在面板里或使用官方无数据界面件，不登记投影。
4. **面板和基础组件不得做业务计算与业务判断。** 计算结果和判断结论由能力层的指标（读）或动作（写）提供，平台对象由内置读法提供。基础组件只能做三种格式化：①把已提供的值填进固定句式（`RecordTemplate`）；②按配置做精确值映射为文字/图标（`valueMap`，用于 `TypedValue`、`InfoBanner`、`ObjectList` 列；语义色由值或属主 `tones` 自带）；③在已完整读到的未分页列表上做纯文字匹配并输出匹配条数（`filteredCount`）。不得算出新值或推业务结论；分页列表必须使用拥有者返回的 `total`，不得拿已加载行数冒充总数。
5. **只用投影已声明的只读输出。** 面板脚本/模板能用的业务值仅限 `usePanelOutput` / `usePanelOutputs` 读出的声明输出（如选中对象与名称、拥有者 `total`、`loadedCount`、`filteredCount`、`dirty`、属主声明的具名标量输出）。仅可用于三处：作为其他成员输入；决定显隐、选中或跳转（判断有没有、是不是、是否为零不算业务计算）；原样填入标题/页签等文字位（可带固定前后缀）。不得读取记录字段或做运算。
6. **展示时不自动写数据。** 加载、恢复地址、选中、重绘时不得发起业务写入；写入只在用户明确操作或智能体明确调用已登记操作时发生。
7. **选组件与调外观顺序。** 前一步满足不了才用下一步：①官方组件默认外观；②外观差异（大小、间距、颜色、排列、某个内置部件显示不显示）直接用面板 CSS（后代选择器，作用域限在本实例）和 `--sdk-*` 主题变量复写，不找平台加外观配置项（优先使用本版组件文档 `docs/components/<Name>.md` 和 `components.json` 公布的部件名；未列出的内部类也可盖，属当前版本实现细节；例子见 `references/panel-authoring/recipes/controls-and-guardrails.md`）；③组件 `config` 配置，只留给行为和数据（点了做什么、读哪条数据、谁能点；隐藏按钮算外观，让本来不许点的东西能点不算）；④在官方组件 Vue 插槽（`#cell-<key>`、`#actions`、`#row-detail`、`#field-<dotPath>`）放置其他组件；⑤自写组件（最后手段）。插槽里只展示传入值的组件在 `manifest.components` 声明，不登记投影；需要另读本体数据的放投影成员并通过 `:inputs="{ target: ref }"` 接入。按行操作声明在 `ObjectList` 投影上，插槽按钮调用该声明。
8. **页头由面板自放。** 平台不绘制页头；需要时在顶部放置 `<page-header>`（不需要则不放），自行提供标题、说明、返回、`:draft="usePanelFormDraft(...)"` 及符合第 2 条的按钮。
9. **公开状态、写入地址与常见做法。** 在 `manifest` 声明所有成员（`manifest.members`）、插槽自写组件（`manifest.components`）与公开状态（`manifest.state`）；无数据官方界面件（`<page-header>`、`<sdk-*>`）不列入成员。
   - 两类状态**必须**声明为公开状态：①决定读者看到哪部分业务内容的状态（页签、筛选、选中项、视图模式）；②打开或切换可填写业务表单的状态（包括新建弹窗开关 `creating`）。不改变业务内容的临时交互（悬停、帮助提示展开、滚动位置）留在 Vue 里。
   - **只有回到同一视图所需的状态**才能标 `deepLink: true`（选中对象、页签、视图模式、列表搜索/筛选/排序）；`creating`、`grantDialog`、`dialog`、`compose`、`editingEntryId` 等弹窗和编辑态**严禁标 `deepLink: true`**。
   - 用 `present` 打开页面或编辑器，用 `fill_form` 在实时表单里填写未保存内容，受托保存时用 `page_action` 请求已声明的保存操作；人和智能体共用同一份表单、同一个操作与同一份权限。常见操作步骤写在 `recipes.md`。
   - 只能由人做的两类操作（规范 2.4.2）：从用户设备选文件的上传/导入由人亲自选文件并提交，智能体只能把页面带到入口；属主标为秘密的字段与一次性秘密仅归操作人填写与接收，智能体既不读取也不代填。
10. **先复用、缺能力找拥有者、翻修逐项核对。** 动手前先查已有组件、投影与面板；缺业务能力（读函数、表单、动作）由拥有者补，缺通用界面件由平台补入官方 SDK；搬已有页面须逐项核对原页面所有可见内容与用户操作。

为 `ObjectList` 的每一张表列显式配置 `labelKey`（并在 `content.messages` 补齐词条），确保空态或筛选无匹配时表头仍完整本地化。

写基础组件：

11. **声明含义，不直调业务接口。** 基础组件不直接请求业务接口，数据按投影声明提供；声明里的 `meaning`、数据端口、配置、输入、输出、操作必须写清，让人和智能体都读得懂。

**机器会拦住的（`panel check` 自动报错，不用死记）**

- `panel.html` 中的 `<style>` 是宿主按实例作用域处理的浏览器原生 CSS，使用普通后代选择器，不要写 Vue SFC 伪选择器 `:deep` 或 `::v-deep`。面板用 Vue 模板，脚本只能引入 `vue` 和 `@ontomato/sdk/panel`；直接调用 `fetch`、`XMLHttpRequest`、`EventSource`、`WebSocket` 报错。
- 无数据界面件使用 `<page-header>`、`<sdk-*>`、`v-sdk-*` 与 `--sdk-*` 变量；直接写 `el-*`、`v-loading`、`--el-*` 或引入 `element-plus` 报错。
- 面板声明、公开状态类型、成员绑定与组件声明（`bindsElement` 表示适用本体类型，实际绑定必须经读法或操作）由 `panel check` 对照 SDK 目录与类型表自动校验。

## 开始工作

- **新建面板或应用：** 先读[Vue 面板开发技能](references/panel-authoring/guide.md)，并选一套[页面模板](references/templates/README.md)。
- **把已经写好的页面搬进产品层：** 先读[把已经写好的页面搬进产品层](references/migrate-existing-page.md)与[应用拆解技能](references/app-standard/guide.md)。
- **命令行、登记、客户动作与指标：** 读[技术说明](GUIDE.md)（`scripts/ontomato.mjs`）和[完整规范](references/standard.md)。当平台提供 [application-design](references/application-design.md) 时，设计或打磨面板前先读它。

回复结果要提供 PDF、看板或 PPT 后续动作时，优先在 `AgentChat` 配置里启用 `resultActions: true`。选中会话的投影声明了 `downloadReportPdf` / `createReportDashboard` 时，内置按钮调用这些属主操作；未声明时，同样按钮通过会话 `send` 发起新 Run。应用自有按钮可调用投影 ref 的 `component.requestArtifactAction(message)`，它遵循同一套会话、忙碌状态、拒绝和“已接受新 Run”判定。`AgentChat` 与 `AgentArtifactPreview` 在没有自定义 `#artifact-actions` 插槽时会保留宿主提供的 artifact actions；自定义插槽会替换它，不要重复画同一组按钮。详见[会话结果动作](references/panel-authoring/recipes/conversation-workbench.md#conversation-result-actions)。

运行 `panel check`，再登记并打开应用入口。工作区和企业连接方式（`application.yml`）见技术说明。需要新建动作时，按 `action save` → `action trial`（`POST /action/trial` 沙箱试跑）→ `action publish`（`POST /action/setStatus`）三步闭环完成；需要新建指标视图时，先读属主上下文并编写定义，用 `metric-view generate` 试跑并采纳；委派取数见[智能体委派](GUIDE.md#agent-delegation)。用中文向用户说明结果。

Action 要启动或推进 Praxis 时，用 `query_runtime` 的 `praxis_*` 脚手架和平台注入的 `ONTOMATO_PRAXIS_URL` / `ONTOMATO_CALLER_TK`。不要把 caller token 声明成业务参数、打印到页面或写进本体对象；沙箱试跑使用真实调用人的 token，外部流程副作用需要按业务 id 做幂等和事后核对。写 Action 前读 [Praxis 脚手架契约](references/praxis-helpers.md)；精确函数签名以运行时 `helpers` 输出为准。
