# 改造平台页面

先看[拆解清单](app-standard/references/decomposition.md)。读现有页面及其业务调用；对每个读和动作，找出权威对象类型、拥有它的服务、页面提供的输入、用户权限，以及成功或被拒后页面显示什么。据此查当前的属主声明和 SDK 目录；缺少所需能力时扩展属主或 SDK。

## 新增具名属主读法或操作

完整样例是定时任务试点 `packages/apps-sdk/examples/panels/schedules-trial/`：`definitions.mjs` 声明它在 `platform:Trigger` 上的投影（列表、摘要、表单和立即运行按钮）、面板与应用；`p/` 是带 `recipes.md` 的面板；`register.mjs` 及其 node 测试经平台登记这些定义。

1. 在业务属主处找出现有的读或动作，及其请求身份、权限和结果。
2. 声明稳定的类型与读法名、目标来源、必填参数、接受的输入类型和结果形状。在属主的读法声明里绑定实际结果契约，类型表由这些绑定推导结果引用、模式和含义。通用行复用 `panelRecordQuery` 等 SDK 契约。专用数据在组件声明里写明属主的引用，例如 `content: { results: ["platform:Action/AnnotatedCode"], required: true }`；原样透传所绑值的端口用 `results: "fromBinding"`。旧的专用短名会被拒绝并给出替代名。平台解析实际放置，并把读者身份传给属主。以共享结果形状返回属主的读取状态和字段错误。新增固定读参数名时，同时把它加进 `packages/apps-sdk/src/catalogue.ts` 的 `PanelData.data["*"].runtimeParams`，保证 `component-catalogue.node-test.mjs` 通过。
3. 声明操作的 ID、输入/结果形状、目标（单个 `targetType`；多目标平台操作用声明式 `targetTypes: { platformTypes?, customerObjects? }`，不得用不可序列化的回调）、效果和批量支持。每个 `form.save` 写操作复用 `@ontomato/contracts/panel-projection` 的 `panelFormSaveInputSchema`（不要手写不含 `submittedFields` 的 `.strict()` 模式，`ObjectForm` 总会发送该字段），并在单元测试里带上 `submittedFields`。浏览器和助手接到同一个属主写入与授权。报告受影响的对象或类型，以便相关读法刷新。新建可识别的对象时，属主必须在 `kind: "success"` 回执里显式返回 `created: { objectType, primaryKey }`；平台在完成事件中以 `operation.created` 转发这一标识，使用方据此打开新对象。不带 `created` 的成功只关闭新建流程，没有标识。`affected.objects` 只用于刷新。
4. 经平台实测登记、读取、确认和派发。覆盖一个已准入的目标和一次属主拒绝，检查用户可见的结果，以及字段错误或受影响对象回执。

## 检查内置面板

从检出的源码构建 SDK 发行目录，然后运行：

```sh
node <this-skill>/scripts/ontomato.mjs panel check <panel-dir> --builtin --sdk-dir <built-sdk-dir>
```

使用含 `sdk.json` 的发行目录。在 Vitest 中直接调用 `checkBuiltinPanelSource(directory, checks)`，传入 contracts 的检查项和由类型表推导出的属主草稿读操作 ID。测试投影展开时使用 SDK 目录和平台类型条目。

用 `panelModuleFor` 直接挂载的组件测试：

- 直接宿主把 `ctx.notify` 路由到 `ElMessage`；涉及反馈时断言可见的消息。
- 用带 `valueSchema` 的 `PanelFormDescription` 作模拟；下拉选项同时提供 `disabled` 和 `disabledReason`。
- `form.save` 描述里把表单成员键写在 `target: { source: "draft", slot: "form" }`。
- 新建成功时，在模拟响应里设 `outcome.created: { objectType, primaryKey }`；`ObjectForm` 从 `created` 取 `@saved` 的主键。

## 编写页面说明的常见任务

在 `recipes.md` 里说明如何用已声明的读法、表单和操作完成常见任务，依据业务属主的规则和该页操作的实际说明。完整样例见业务知识页的 `packages/ontology-manager/resources/builtin-panels/business-knowledge/recipes.md`。

## 新增官方 SDK 组件

已有组件的端口能表达这种交互时就用它。官方组件不分“仅平台可用”和“应用可用”两档：登记进公开 SDK 目录的组件必须能在面板中使用；无法声明式放置的平台外壳装配件不登记，作为宿主内部件。不得因应用需求在共享对话页或外壳组件里加应用专属分支，应扩展通用组件或属主声明。新组件在实现旁记录以下五部分，便于作者从已发布的目录组合使用。

| 部分 | 声明什么 |
| --- | --- |
| 含义 | 组件呈现什么或让人做什么，在页面上担任什么角色。 |
| 所需数据 | 它消费的具名属主结果、结果类型，以及加载中、空、被拒和读取失败时怎样显示。 |
| 配置 | 投影可设置的显示选项，及其类型和默认值。 |
| 输入 | 放置处提供的带类型值，如当前选中的对象。 |
| 输出与操作 | 更新面板状态的事件，以及组件能触发的属主操作。 |

以 `ObjectSummary` 为例：它有一项必需的记录数据和一个已声明的名称输出。新增官方组件时：

1. 通过 SDK 公共入口导出组件，登记其模板名，并添加目录声明。给它一个带包名的 ID 供投影登记，声明它接受的每项数据、输入和操作。
2. 新增 `platform:Action/AnnotatedCode` 这类公开读结果时，在读契约中登记其模式，并更新列举支持的结果 ID 的目录条目与目录测试夹具。
3. 在组件 `defineProps` 的 JSDoc 中写配置，在组件上声明事件和插槽；SDK 构建据此生成目录配置和组件文档。每个只读输出在 `readOnlyOutputs` 中声明端口，并用 `useMemberOutput` 发布。组件同时声明父级 `record` 数据和带 `rowType` 的 `rows` 数据时，面向行的端口类型写 `objectType: "@data:rows"`，避免展开时回退到父类型。
4. 运行 SDK 目录与发行检查，以及挂载真实投影的宿主级 Vue 测试；核对输入输出类型、加载与属主拒绝、已声明的操作和已发布的组件引用。
