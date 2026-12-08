# 可用性、窄容器与投影

关闭的编辑器或不可用的操作用 `v-if` 卸载。组件声明了 `when` 或 `disabledWhen` 时，用它们表达当前可用性，使人与助手面对同一入口的同一套门控。同一对象的其他页签、折叠区块或详情背后的列表用 `v-show` 保留，以保住其中的表单与列表交互。具名插槽 `#actions` 始终声明，把条件内容放在插槽内部。

用 `const root = ref(null); const narrow = usePanelNarrow(root)` 测量容器，并在布局元素上写 `ref="root"`。该钩子默认读取 `--pane-narrow-breakpoint`，也可显式传 `{ token }`。用其结果在对话旁直接打开选中项详情，布局本身用 CSS `@container`。窄容器中的 `ObjectList` 表格可给次要列声明 `minContainerWidth`（像素），容器窄于该宽度时自动隐藏这些列，且至少保留一列可见。本地返回经 `usePanelBack`；表单弹窗按[保护表单弹窗](../../management-pages.md#保护表单弹窗)写。

`<projection>` 会包一层 `.sdk-panel-member` 外壳，组件挂载时可能短暂显示加载态。在紧凑插槽中要约束这层外壳。应用菜单角标可在尾随投影上限定 `.menu-count:not(:has(.sdk-object-count)) { display: none; }`，以隐藏占位与空白间距。在可见菜单项的插槽内用 `v-if`，使隐藏或无权进入的入口不挂载读取。
