# Open the page composer and inline conversation entries

Platform conversation shell chrome (`AgentShell`, sidebar history column, dockable page shell) belongs to the platform
host — never import `@ontomato/sdk/chat` in `panel.mjs` (direct panels allow only `vue` and `@ontomato/sdk/panel`).
Inside a registered panel, choose between two official projection members:

- **Embedded multi-turn chat (`AgentChat`).** Place it as in the
  [conversation workbench skeleton](conversation-workbench.md#application-tree-skeleton) and set `"pageComposer": "none"`
  on any application entry hosting it, so the page has one composer. Its reads, operations, `draft`, `cancelRunId` and
  `resultActions` are described on `sdk read docs/components/AgentChat.md`.
- **Button entry (`ConversationEntry`, `presentation: "button"`, default):** a button that opens the page composer with the
  projection's `conversationEntry.target` agent and optional opening line (`prefill`, or `prefillKey` in the placing
  panel's `content.messages`). The reader still sends the message.
- **Inline composer (`ConversationEntry`, `presentation: "inline"`):** when a page itself serves as a conversation entry
  (such as a workspace home), set `"presentation": "inline"` in the projection's `config` and `"pageComposer": "none"`
  on that entry in `panelUses` so the host hides the bottom floating composer. While mounted, the inline
  `ConversationEntry` also serves sibling `ConversationEntry` buttons on the same page; submitting enters the platform
  conversation shell with that agent. Its other options (`placeholderKey`, `minLines`, `attachPage`, `@sent`) are on
  `sdk read docs/components/ConversationEntry.md`.

`projections/<entry-projection-id>.json`:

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

The panel places it with `"askAssistant": { "target": { "projectionId": "<entry-projection-id>" } }` in
`manifest.members` and draws it with `<projection slot="askAssistant"></projection>`. The agent is the projection's
`conversationEntry.target`: `{ "kind": "page-default" }`, `{ "kind": "id", "id" }` or `{ "kind": "preset", "agentKind" }`.

`application.json` (`panelUses[]` entry):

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

To show the current conversation agent in the page's own header, read `AgentPicker`'s read-only `selectedAgentDisplay` as in [Conversation workbench](conversation-workbench.md#composition).
