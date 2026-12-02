# 编写 OntoPlato 面板

1. **动笔前先查可用读法与操作。** 运行 `node <this-skill>/scripts/ontomato.mjs panel type <type-id>`（加 `--read <name>` 查看单个读法的参数与 `resultSchema`）：
   - **客户本体类**（如 `Student`、`Order`）：投影只能绑定读函数或写函数（`bindsElement` 仅表示适用类型，单写对象类会被拒绝）。绑定平台通用读法（`query`、`record`、`form`、`createForm`）、指标视图（MetricView）和动作（Action，含目标动作与通过 `panel type --all` 查看的顶层无目标动作）。
   - **平台类型**（`platform:*`，如 `platform:Relationship`、`platform:Application`）：绑定平台内置读法与管理操作。
2. **严守职责与写法边界：**
   - **层级**：平台侧栏 → 应用默认菜单或外框面板 → 当前入口面板 → 嵌套面板、投影与无数据 SDK 界面件。
   - **组件选型与复用顺序**：遵循[组件与资产复用顺序](recipes/component-vs-panel-responsibility.md#组件与资产复用顺序权威规则)及[控件与护栏](recipes/controls-and-guardrails.md#用面板-css-覆盖官方组件外观)。
   - **成员值只写在一处**：固定配置写在成员 `config` 里，随页面变化的值以 `:values` 写在放置处。`:inputs` 仅传目录列出的输入端口，并作为独立实例渲染（不共享面板级表单草稿或输出）；同一个键若在两处重复出现会被离线校验拒绝（保留 `:values`，删除 `config` 中的副本）。详见 [FIELDS.md](FIELDS.md#where-a-members-value-is-written)。
   - **逻辑归能力层、排布联动归面板**：业务计算与判断留在 MetricView / Action / 平台内置读法；面板只负责布局（`@container`/Flex/Grid）、类型化公开状态、显隐、扁平导航（`panelAddress`）与只读输出（`usePanelOutput`/`usePanelOutputs`）。
3. **选用匹配的[页面模板](../templates/README.md)**（搬迁已有页面请同步阅读[把已有页面搬进产品层](../migrate-existing-page.md)）：
   - 需要页头时在顶部放置 `<page-header>` 并用 `usePanelFormDraft("form")` 接保存/放弃；本地界面操作用 `<sdk-button>`，业务写入用 `OperationButton` 或已声明成员操作。
   - 一律使用 `<sdk-*>`、`v-sdk-*`、`--sdk-*` 与 `usePanelContext().notify()`；禁用 `el-*`、`--el-*`、`v-loading`、`element-plus` 与直接 `fetch`/`XMLHttpRequest`。
   - 关闭或不可用的表单与操作用 `v-if` 卸载；同对象页签与后台列表用 `v-show` 保留；离开脏表单前先确认。
   - 公开状态与 `deepLink` 严格遵循[扁平 URL 参数与 `deepLink` 规则](recipes/url-parameters.md#公开状态与-deeplink-规则权威规则)。
4. **校验、预览与发布。** 对应用根目录运行 `panel check`，在应用构建器中预览候选提交，按[检查、预览与发布](../../GUIDE.md#检查预览与发布)上线，并在整页与对话旁两种宽度下核对效果；异常时查阅[故障排查](recipes/troubleshooting.md)。

每个自有面板放在 `panels/<panelId>/`（`panel.json` 含 manifest 与元数据，成员按 ID 引用投影），自有投影放在 `projections/<projectionId>.json`，根 `application.json` 定义入口与元数据（参见[应用源码结构](../../GUIDE.md#应用源码结构)与[双入口模板](../templates/two-entry-catalog-detail/README.md)）。交付时给出已发布入口的站内相对路径；需要外部 `standalone=1` 链接时在 `application.json` 中设 `"allowStandalone": true`。

## 在页面中验收智能体可控性

人与智能体操作同一套表单、按钮、接口与权限。在对话旁打开已发布入口、选中一条测试记录并在页面输入框中选定助手，验证四步：

1. **观察与读取**：“当前打开的是哪页、哪个页签、哪条记录？读一下这条记录的 [字段]。”
2. **导航与切态**：“切换到 [另一条记录 / 页签 / 打开新建弹窗]。”确认面板原位更新且不刷新页面、不写数据。
3. **直接填表单**：“把表单里的 [字段] 改成 [值]，先不保存。”确认助手通过 `fill_form` 直接写入实时表单且保持未保存；尝试用 `present` 切换脏表单目标或卸载它时返回 `blocked_unsaved`。
4. **保存 / 执行**：“保存当前表单 / 对这条记录执行 [已声明操作]。”确认默认走确认流（等待期间人工改表单会使确认失效），成功后列表与指标自动刷新。

只读页只需验证观察、导航与切态。按任务索引的配方见 [SKILL.md](../../SKILL.md#你想做什么--去哪看)，契约参考见 [FIELDS.md](FIELDS.md) 与 [RUNTIME.md](RUNTIME.md)。
