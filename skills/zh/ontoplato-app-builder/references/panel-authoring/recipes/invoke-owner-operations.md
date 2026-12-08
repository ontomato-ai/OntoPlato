# 调用已声明的属主操作

优先挂载 `OperationButton`。它可执行平台操作（`kind: "PlatformOperation"`）与客户业务 Action（`kind: "Action"`，有目标或无目标），操作不可用时显示属主给出的原因，并有紧凑的 `iconOnly` 形态；其选项见 `sdk read docs/components/OperationButton.md`。

### 在 `OperationButton` 上接客户业务 `Action`

在投影文件中设 `"componentId": "@ontomato/sdk:OperationButton"`，在 `inputs` 下声明对象或对象列表输入（投影不声明读法时可省略 `"data"`），把 `operations.<localName>.operation` 绑定到 `{ "kind": "Action", "id": "<action-id>" }`，并让 `config.operation` 指向 `"<localName>"`：

```json
{
  "componentId": "@ontomato/sdk:OperationButton",
  "inputs": {
    "target": { "kind": "object", "objectType": "ExpenseClaim" }
  },
  "outputs": {},
  "operations": {
    "approve": {
      "operation": { "kind": "Action", "id": "expense.approve" },
      "target": { "input": "target" }
    }
  },
  "config": {
    "operation": "approve",
    "type": "primary",
    "hideWhenUnavailable": true
  },
  "name": "approve-expense",
  "description": "Approve the selected expense claim",
  "visibility": "domain"
}
```

然后在 `panel.json` 中用 `"inputs": { "target": { "state": "selected" } }` 放置该投影。无目标的客户 `Action`（如新建记录或执行全局任务）不声明目标输入，操作也不写 `target`；见[客户 `ObjectType` 表单与无目标动作](customer-object-forms-and-actions.md)。

### 自绘按钮或菜单（`usePanelOperation`）

自绘按钮或菜单时，在同步 setup 中调用 `usePanelOperation(member, name, options?)`。可见控件与钩子使用相同的可用与禁用条件，共用的操作后行为放在 `onSettled` 中。挂载的钩子会自动登记该操作，使读者点击与 `page_action` 共用同一目标、确认与收尾。后台流程，或要在弹窗按钮挂载前读取其操作时，传 `entry: false`（见[操作 ID 与写入结果](../RUNTIME.md#operation-ids-and-write-results)）。

```js
const { run, running, operation } = usePanelOperation("archive", "archive", {
  available: () => detailReady.value,
  disabled: () => saving.value,
  onSettled: (receipt) => {
    if (receipt.response?.outcome?.kind === "success") return goBack();
  },
});
```

按钮点击时调用 `run()`，禁用状态用 `!operation || saving || running`，仅在 `detailReady` 时显示按钮。若在点击处理中先把自管标志设为 `true` 再调用 `run()`，而同一标志又作为 `options.busy` 传入，这次点击就不会执行；要跟踪钩子自身的运行，用它返回的 `running`。

助手执行行操作时，`rowKey` 必须严格是 `<ClassName>:<primaryKey>` 格式：从快照行原样复制，与已声明的操作 ID 一起传给 `page_action`。
