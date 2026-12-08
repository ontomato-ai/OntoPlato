# 打开页面输入框与内嵌对话入口

平台对话外壳（`AgentShell`、侧栏历史列、可停靠的页面外壳）归平台宿主所有——不要在 `panel.mjs` 中导入 `@ontomato/sdk/chat`（直接面板只允许 `vue` 与 `@ontomato/sdk/panel`）。在已登记面板中，从两种官方投影成员中选择：

- **内嵌多轮对话（`AgentChat`）。** 按[会话工作台骨架](conversation-workbench.md#应用目录树骨架)放置，并在承载它的应用入口上设 `"pageComposer": "none"`，使页面只有一个输入框。其读法、操作、`draft`、`cancelRunId` 与 `resultActions` 见 `sdk read docs/components/AgentChat.md`。
- **按钮入口（`ConversationEntry`，`presentation: "button"`，默认）：** 一个按钮，点击后用投影 `conversationEntry.target` 指定的助手打开页面输入框，可带开场白（`prefill`，或放置方面板 `content.messages` 中的 `prefillKey`）。消息仍由读者自己发送。
- **内嵌输入框（`ConversationEntry`，`presentation: "inline"`）：** 页面本身就是对话入口（如工作区首页）时，在投影 `config` 中设 `"presentation": "inline"`，并在 `panelUses` 中该入口上设 `"pageComposer": "none"`，让宿主隐藏底部浮动输入框。内嵌 `ConversationEntry` 挂载期间还为同页其他 `ConversationEntry` 按钮服务；提交后以该助手进入平台对话外壳。其他选项（`placeholderKey`、`minLines`、`attachPage`、`@sent`）见 `sdk read docs/components/ConversationEntry.md`。

`projections/<entry-projection-id>.json`：

```json
{
  "name": "Ask the assistant",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:ConversationEntry",
  "inputs": {},
  "outputs": {},
  "config": { "presentation": "inline", "placeholderKey": "chat.placeholder", "minLines": 3 },
  "conversationEntry": {
    "target": { "kind": "id", "id": "<agent-uuid>" },
    "prefillKey": "chat.opening"
  }
}
```

面板在 `manifest.members` 中用 `"askAssistant": { "target": { "projectionId": "<entry-projection-id>" } }` 放置它，并以 `<projection slot="askAssistant"></projection>` 绘制。助手由投影的 `conversationEntry.target` 指定：`{ "kind": "page-default" }`、`{ "kind": "id", "id" }` 或 `{ "kind": "preset", "agentKind" }`。

`application.json`（`panelUses[]` 中的一项）：

```json
{
  "id": "home",
  "pageKey": "home",
  "panelId": "<panel-id>",
  "path": "/applications/app-my-app/home",
  "pageComposer": "none",
  "names": { "en": "Home", "zh-CN": "首页" }
}
```

页头要显示当前对话助手时，按[会话工作台](conversation-workbench.md#组成)读取 `AgentPicker` 的只读输出 `selectedAgentDisplay`。
