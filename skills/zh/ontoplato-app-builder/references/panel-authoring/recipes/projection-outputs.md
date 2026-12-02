# 只读投影输出

业务数据一律通过投影渲染。在同步 Vue `setup` 中使用 `usePanelOutput(member, name)` 读取已声明的只读输出——它不会主动发起请求，只有挂载对应投影后组件才会取数。当生产方暂时隐藏但输出仍控制外围布局时用 `v-show` 保留挂载；尾随投影（如 `<app-menu #item-trailing>` 内）放在紧凑容器中；依赖该输出的界面在其输入就绪后再挂载。

可直接把一个成员的只读输出接到另一个成员的输入，例如将 `ObjectForm` 成员 `form` 接到 `AnnotatedCode.currentCode`：

```json
{
  "inputs": {
    "currentCode": { "output": { "member": "form", "name": "draft", "path": "/function/code" } },
    "language": { "literal": "python" }
  }
}
```

（当 `config.language`、`inputs.language` 或 `content` 提供受支持语言时，`AnnotatedCode` 自动启用零依赖语法高亮。）

读取嵌套字段用 JSON Pointer，读取整个输出则省略 `path`。将 `usePanelOutput("list", "listed")`、`usePanelOutput("form", "draft")` 等只读输出留在可写 `manifest.state` 之外。内联简写成员上的 `state` 会展开为组件声明的对应输入/输出与读参数；`outputs` 键保留给正式放置。

完整组件数据端口、配置、插槽、事件与输出定义请直接查阅 SDK 目录（见[离线校验与 SDK 组件参考](offline-check-and-sdk-docs.md)）：

- **分组概览**：`node <this-skill>/scripts/ontomato.mjs sdk read docs/components.md`
- **组件单页**：`node <this-skill>/scripts/ontomato.mjs sdk read docs/components/<ComponentId>.md`（如 `ObjectList.md`、`ObjectForm.md`、`OperationButton.md`、`ConversationEntry.md`）
- **界面件与主题变量**：`sdk read docs/components/ui-primitives.md` 与 `sdk read docs/components/theme-tokens.md`
