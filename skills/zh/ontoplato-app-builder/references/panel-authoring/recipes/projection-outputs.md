# 只读投影输出

业务数据一律通过投影渲染。在同步 Vue `setup` 中使用 `usePanelOutput(member, name)` 读取已声明的只读输出——它不会主动发起请求，只有挂载对应投影后组件才会取数。当生产方暂时隐藏但输出仍控制外围布局时用 `v-show` 保留挂载；尾随投影（如 `<app-menu #item-trailing>` 内）放在紧凑容器中；依赖该输出的界面在其输入就绪后再挂载。

可在另一个成员的放置中把某成员的只读输出直接接到它的输入，例如在代码成员的放置中把 `ObjectForm` 成员 `form` 接到 `AnnotatedCode.currentCode`：

```json
{
  "inputs": {
    "currentCode": { "output": { "member": "form", "name": "draft", "path": "/function/code" } },
    "language": { "literal": "python" }
  }
}
```

读取嵌套字段用 JSON Pointer，读取整个输出则省略 `path`。将 `usePanelOutput("list", "listed")`、`usePanelOutput("form", "draft")` 等只读输出留在可写 `manifest.state` 之外。可写输出只能经放置的 `outputs` 写入状态（[端口](../FIELDS.md#ports)）。
