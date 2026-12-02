# 组件与面板职责及复用顺序

- **展示归通用组件。** 基础组件按投影声明呈现业务字段、图形、选项与可执行操作。SDK 目录里的 `bindsElement` 仅表示适用本体元素类型，每次实际投影绑定都必须经由已声明的读法或操作（单写对象类会被拒绝）。
- **逻辑归能力层，格式化归组件。** 业务计算、聚合与业务判断（如“超过 3 天判超期”）归指标 `MetricView`（读）、动作 `Action`（写）或平台内置读法。基础组件只能对已提供的值做三种格式化：
  1. **拥有者给数字，组件填固定句式**：将指标（`data.result`）或记录绑定到 `RecordTemplate`（如 `template: "共 {total} 人，其中 {pending} 人待审"`）。
  2. **精确值映射 `valueMap`**：在 `TypedValue`、`RecordTemplate`、`InfoBanner` 或 `ObjectList` 列中将原始枚举/布尔/状态映射为本地化 `label` / `labelKey` / `labels` 与平台 `icon`（纯精确匹配，不得做算术或区间判断；语义色随值或属主 `record.tones` 传递，不写在 `valueMap` 里）。
  3. **完整未分页列表上的本地纯文字匹配**：`ObjectList` 对完整未分页 `panelRecordList` 做本地筛选并输出 `filteredCount`。分页读取（`panelRecordQuery`）或带业务口径的筛选必须走拥有者读法，总数严格使用拥有者返回的 `total`（不得拿已加载行数冒充）。
- **面板只管排布与联动。** 面板编排成员位置、维护类型化公开状态，并通过只读投影输出（`usePanelOutput` / `usePanelOutputs`）驱动成员输入、显隐/相等/为零判断（这些不算业务计算）、导航或纯文字位（标题、页签、带固定前后缀的计数）。严禁在面板中读取原始记录字段或计算业务值；尚未保存的表单草稿不属于本体数据。

## 组件与资产复用顺序（权威规则）

动手前先查已有组件、投影与面板；遵循以下五级顺序，只有前一步确实满足不了时才进入下一步：

1. **官方组件默认外观与已有投影。** 先用 `node <this-skill>/scripts/ontomato.mjs panel projections` 查找可复用投影，用 `panel type <type-id> --read <name>` 对照 `sdk read docs/components.md` 与 `sdk read docs/components/<ComponentId>.md` 的数据端口选用官方组件。
2. **外观差异用面板 CSS 与主题变量复写。** 尺寸、间距、颜色、边框、圆角、排布或显示/隐藏某个内置部件，全部直接用面板作用域 CSS 或 `--sdk-*` 主题变量覆盖——绝不为此向平台申请外观 `config` 项，也不为换样式自写组件。优先使用当前 SDK 发行版在 `docs/components/<ComponentId>.md` 和 `components.json` 中公布的部件类名（未列出的内部类也可作实现细节覆盖）。具体示例见[控件、样式与护栏](controls-and-guardrails.md#用面板-css-覆盖官方组件外观)。
3. **组件 `config`（仅管行为与数据）。** 用于配置读取或展示哪些数据、字段、列（`width`、`minWidth`、`kind`、`valueMap`、`timeFormat`）、行操作（`rowActions`）、`ObjectForm` 的 `presentation`（`"cards" | "tabs" | "steps"`）与 `groups`、`OperationButton` 的文案/语气/`hideWhenUnavailable` 或 `pageSize`。隐藏内置按钮属于外观（走 CSS）；让不可用或无权的操作变得可点属于行为与权限，绝不能靠 CSS 绕过。
4. **官方组件标准 Vue 插槽。** 在 `#cell-<key>`、`#actions`、`#row-detail` 或 `#field-<dotPath>` 中放置聚焦的插槽专用域组件（声明于 `manifest.components`）或嵌套投影 `<projection :inputs="{ target: ref }">`。
5. **自写域专用组件（最后手段）。** 仅当前四步都覆盖不了整块展示或交互时，用 `component register <directory>` 登记域组件，写清 `meaning`、`data`（无读投影填 `{}`，具名读法 `results` 对齐 `panel type` 返回 ID 如 `"panelRecord"`；插槽专用组件省略 `data`）、数组 `config` 与 `operations`、对象 `inputs`/`outputs`/`readOnlyOutputs`（允许 `{}`）以及 `ports`（`{ props, events, slots }`）。不要写顶层 `description` 或 `declaration.visibility`，也不要把整张页面包进单个自定义组件。缺失通用页面积木时应反馈平台补入官方 SDK，缺失业务读法或动作时由能力拥有者补充。
