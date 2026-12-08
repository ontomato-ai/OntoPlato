# 布局、`<page-header>` 与容器响应式

- **宿主内容盒。** 每个入口（整页或对话旁）拿到的内容盒都不带宿主页头、宿主内边距或外层卡片框。外边距与布局直接写在面板 CSS 中（例如 `padding: var(--spacing-lg) var(--page-gutter) var(--page-content-gap)`）。平台把页面输入框浮在视口之上，不占用内容盒——不要为它预留额外的底部内边距。
- **按容器响应。** 优先使用相对容器的尺寸与 CSS `@container`，不要用 `window.innerWidth` 或视口单位（`vh`/`vw`/`dvh`），使同一份代码在整页、嵌入其他面板与对话旁都能用。容器没有确定高度时随内容自然增高；有确定高度时，要么增高并让外层容器滚动，要么撑满容器并让所需的子区域滚动。
- **投影成员盒与组件外观。** 每个 `<projection>` 都渲染在平台的 `.sdk-panel-member[data-member="<slot>"]` 外壳中。这层外壳属于面板自己的布局：成员需要撑满确定高度的 grid 或 flex 单元格时，显式约束这层外壳（例如 `.chat-column > .sdk-panel-member { height: 100%; min-height: 0; }`）。不写这条声明，成员盒就随内容增高；里面的组件无法替你推断单元格高度。调整官方组件的视觉外观（尺寸、间距、颜色、排布或隐藏某个内置部件）时，针对 `[data-member="<slot>"]` 与 `docs/components/<Name>.md` 公布的部件类名写限定作用域的面板 CSS（或覆盖 `--sdk-*` 主题变量），不要为外观申请 `config` 选项；见[用面板 CSS 覆盖官方组件外观](controls-and-guardrails.md#用面板-css-覆盖官方组件外观)。
- **合适时复用 SDK 布局组件。** 主从分栏用 `<two-pane-layout>`（`sdk read docs/components/TwoPaneLayout.md`），自带窄屏详情切换与返回处理（工作台外壳用 `<workbench-layout>`）；其他布局用普通 HTML、CSS grid/flex 与 Vue。从匹配的[页面模板](../../templates/README.md)起步。
- **按钮分类：**
  1. **仅本地界面交互**（打开/关闭新建弹窗、切换页签/视图模式、导航、返回、放弃未保存草稿）：在 `panel.html` 中直接写 `<sdk-button>`，不登记投影。
  2. **直接业务写入**（删除、审批、发布、运行任务、停用）：放置 `OperationButton` 投影、`ObjectList` 的 `config.rowActions` 项，或调用已声明成员绑定的 `ObjectHeader` `operations` 项。
  3. **表单保存 / 放弃**：用 `ObjectForm` 自带的操作栏（`config.actions: "footer" | "create-only"`），或把表单成员接到 `<page-header :draft="usePanelFormDraft('form')">`（保存与放弃都作用于同一个表单成员，无需另建保存投影）。
- **纯展示的 `<page-header>`。** 页面需要页头时把 `<page-header>` 放在 `panel.html` 顶部（无页头的页面省略）：
  - `title`（字符串）或 `#title` 插槽（例如用 `ObjectHeader` 的 `<projection slot="headerTitle"></projection>`）
  - `#title` 中放单行 `ObjectHeader` 时，设 `config.subtitle: ""`（属主类型声明了状态字段时再设 `config.statusField`），把页面持有的值以 `:values="{ fallbackTitle: selectedKey }"` 传入，描述性内容用 `TypedValue` 放进 `#description`。永不变化的值改写在投影的 `config` 中；`<Projection>` 上没有其他属性能配置组件，同一个值写在两处会被离线校验报错。`ObjectHeader` 抬头标题是对象的显示名，取自该类的显示字段；类没配显示字段时显示主键；需要显示名时，请用户在本体里给该类配显示字段。
  - 可选 `back-label` + `@back`（详情入口接 `navigateBack(CATALOG_PATH)`，面板内视图接 `usePanelBack`）
  - 自定义操作一律声明 `<template #actions>`，可见条件写在插槽内部。当前视图或模式下不可用的操作用 `v-if` 卸载（或用 `usePanelOperation(..., { available })` 门控），使不活跃的入口不再登记给 `page_action`。只有一种情况用 `v-show`：当前确实可执行的删除按钮，需要在平台清除已删除的 `selected` 期间保持挂载，直到其 `@done` 回执完成导航（或在 `usePanelOperation` 的 `onSettled` 回调里处理删除后的导航）。
  - `:draft="formDraft"` 接 `usePanelFormDraft("form")`，自动提供保存、放弃与未保存提示

```html
<page-header :title="selectedTitle" :back-label="t('detail.back')" :draft="formDraft" @back="goBack">
  <template #actions>
    <!-- 模式下无效的操作用 v-if 卸载；只有需要让可执行的删除保持挂载直到 @done 导航时才用 v-show。 -->
    <projection v-if="deleteAllowed" v-show="selectedKey && ready" slot="remove" @done="onRemoveDone"></projection>
  </template>
</page-header>
```

```js
import { mountPanel, usePanelContext, usePanelFormDraft } from "@ontomato/sdk/panel";

await mountPanel({
  setup() {
    const { navigateBack } = usePanelContext();
    const formDraft = usePanelFormDraft("form");
    // 有站内上一页时后退一步，否则回到 CATALOG_PATH，并走统一的未保存修改保护。
    const goBack = () => navigateBack(CATALOG_PATH);
    return { formDraft, goBack };
  },
});
```

- **全宽目录 → 全宽详情。** 使用[双入口模板](../../templates/two-entry-catalog-detail/README.md)。详情入口按[应用源码结构](../../../GUIDE.md#应用源码结构)声明：设 `inMenu: false` 后同样要列入首次发布的 `initialOpenEntryIds`。
