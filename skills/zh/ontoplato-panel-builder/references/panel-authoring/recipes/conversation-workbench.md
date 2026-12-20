# 搭建会话工作台页面

在应用中做对话时，放置官方 `AgentChat` 组件，用样式复写与插槽定制；它缺少应用所需能力时，向平台申请增强 `AgentChat`。

以实时对话为中心的页面使用官方 SDK 积木搭建，不要导入或复制平台外壳。官方组件不分“仅平台可用”和“应用可用”：平台页面用到的页面积木若目录中没有提供，应反馈缺失的通用积木，而不是改产品代码或在面板里重新实现。

下文每个组件成员都是 `projections/<projectionId>.json` 中的投影文件，由 `manifest.members` 放置；两类文件的字段见 [FIELDS.md](../FIELDS.md)。

## 组成

会话工作台通常由四个协作成员加上应用自己的插槽内容组成：

1. **助手导航** —— 一个绑定 `platform:AgentDefinition.conversationCandidates` 的 `ObjectList` 投影，使列表与输入框使用同一份按入口限定的结果。它的 `choose` 事件携带所选助手的对象引用：写入 `agentTarget`，并以其主键作为 `agentId` 深链。列头切换器用 `config.variant: "head"` 的 `AgentPicker` 投影：`data.rows` 绑定 `platform:AgentDefinition.conversationCandidates`，`inputs.selected` 与 `outputs.selected` 都接到与对话相同的 `agentTarget` 状态。紧凑的列头触发器显示所选名称与下拉箭头，展开菜单使用读法返回的标签、描述与头像。选择器写入读者点击的引用，默认值由对话解析。已有候选的 `ConversationEntry` 插槽仍可传入 `agents`、`agentId` 与 `label` 并处理 `select`。
2. **全部任务/会话列表** —— 一个绑定 `platform:AgentSession.tasks` 的 `ObjectList` 投影。显式传入读参数，不要依赖服务端的页面特例：
   - `search`：关键字；
   - `limit`：每页条数；
   - `cursor`：属主游标；
   - `agentId` / `agentIds`：一个或多个助手 UUID；
   - `agentKinds`：一个或多个助手种类；
   - `origins`：数组，如 `["user", "scheduled"]`（第三种来源是 `delegated`；不限来源时省略该参数）；
   - `workspaceId`：工作区 UUID，或字面量 `"none"`。

   无论用户发起还是定时来源的会话，行的 `primaryKey` 都是对话会话 ID。用 `@choose` 接行激活，并把该键写入对话的 `sessionId` 状态。常用行字段有 `title`、`agentId`、`agentName`、`agentKind`、`origin`、`workspaceId`、`createdAt`、`updatedAt`、`favorite`、`status`、`running`、`runningStatus` 与 `latestRun`。属主输出 `openPath` 是平台对话外壳的地址；内嵌工作台通常直接使用会话标识，而不跳转过去。
3. **对话中心** —— 一个 `AgentChat` 投影。在 `conversationEntry` 中声明其初始选择。`agentTarget` 与 `sessionTarget` 接到所选对象，`agentId` 与 `sessionId` 接到它们的深链键，`artifact` 接到预览的选中项。在应用入口上设 `"pageComposer": "none"`。对话自己持有平台会话历史，面板不得重复。打开跨助手的历史会话时，对话会发出 `update:agentId`。
4. **对话旁的产物预览** —— 一个 `AgentArtifactPreview` 投影，其 `artifact` 输入与输出接到与对话 `artifact` 端口相同的面板状态。对话中的产物卡片发出可序列化的 `{ sessionId, runId, path, title? }` 目标；预览经已登录读者的对话宿主解析内容。
5. **定时任务创建** —— 嵌套平台定时任务面板 `builtin-product-scheduled-tasks` 并绑定其公开状态。这样复用属主真实的新建表单、校验、权限检查与结果处理，而不是复制它们。

做动态助手链接时，把可选的标量输入 `agentKind` 接到放置方面板中的请求状态（解析方式见 `sdk read docs/components/AgentChat.md`）。放置页消费 URL 请求时，通过对话已有的 `status`、`error` 与 `agentTarget` 端口处理结果：被拒时保留草稿，请求结束后清掉这次性请求。

需要单独的标题时，用 `usePanelOutput("picker", "selectedAgentDisplay")` 读取选择器的 `selectedAgentDisplay`。它只携带所选已授权行的 `{ id, name, icon }`。刷新期间，同一选择可继续显示上次已知的行；所选行缺失或被明确拒绝时清空该输出。只对当前对话中匹配的助手使用它。各选择器的候选列表与可写选择引用保持原有绑定。

## 草稿文本与外部停止按钮

把对话投影的 `draft` 输入与输出接到同一个只属于当前对话的字符串状态字段，即可预填输入框；支持 `?prefill` 链接的应用消费该查询参数并把文本写入一次。对话外的停止按钮以对话的只读输出 `cancelRunId` 作为 `runId`，对所选会话执行已登记的 `cancel` 操作，且只在该输出有值时提供。

## 应用目录树骨架

`application.json` 片段：

```json
{
  "panelUses": [
    {
      "id": "workbench",
      "pageKey": "workbench",
      "panelId": "conversation-workbench",
      "path": "/applications/app-example/workbench",
      "pageComposer": "none",
      "names": { "en": "Conversation workbench" }
    }
  ],
  "initialOpenEntryIds": ["workbench"]
}
```

`panels/conversation-workbench/panel.json` 片段：

```json
{
  "name": "Conversation workbench",
  "description": "Agent conversations, task history, artifact preview, and scheduled-task creation.",
  "visibility": "domain",
  "manifest": {
    "state": {
      "agent": { "type": { "kind": "scalar", "type": "string" }, "default": null, "deepLink": true },
      "session": { "type": { "kind": "scalar", "type": "string" }, "default": null, "deepLink": true },
      "selectedAgent": { "type": { "kind": "object", "objectType": "platform:AgentDefinition" }, "default": null },
      "selectedSession": { "type": { "kind": "object", "objectType": "platform:AgentSession" }, "default": null },
      "artifact": { "type": { "kind": "json" }, "default": null },
      "scheduleCompose": { "type": { "kind": "scalar", "type": "string" }, "default": null },
      "scheduleValues": { "type": { "kind": "json" }, "default": null },
      "createdTask": { "type": { "kind": "object", "objectType": "platform:Trigger" }, "default": null },
      "createCancelled": { "type": { "kind": "scalar", "type": "boolean" }, "default": null }
    },
    "members": {
      "agents": { "target": { "projectionId": "<agents-projection-uuid>" } },
      "tasks": { "target": { "projectionId": "<tasks-projection-uuid>" } },
      "chat": {
        "target": { "projectionId": "<chat-projection-uuid>" },
        "inputs": {
          "agentTarget": { "state": "selectedAgent" },
          "sessionTarget": { "state": "selectedSession" },
          "agentId": { "state": "agent" },
          "sessionId": { "state": "session" },
          "artifact": { "state": "artifact" }
        },
        "outputs": {
          "agentTarget": { "state": "selectedAgent" },
          "sessionTarget": { "state": "selectedSession" },
          "agentId": { "state": "agent" },
          "sessionId": { "state": "session" },
          "artifact": { "state": "artifact" }
        }
      },
      "preview": {
        "target": { "projectionId": "<preview-projection-uuid>" },
        "inputs": { "artifact": { "state": "artifact" } },
        "outputs": { "artifact": { "state": "artifact" } }
      },
      "schedules": {
        "target": { "panelId": "builtin-product-scheduled-tasks" },
        "inputs": {
          "workspace": { "literal": "agent" },
          "app": { "literal": "agents" },
          "workspaceAgent": { "state": "agent" },
          "workspaceCompose": { "state": "scheduleCompose" },
          "initialValues": { "state": "scheduleValues" }
        },
        "outputs": {
          "workspaceCompose": { "state": "scheduleCompose" },
          "createdTask": { "state": "createdTask" },
          "createCancelled": { "state": "createCancelled" }
        }
      }
    }
  }
}
```

`projections/<chat-projection-uuid>.json`：

```json
{
  "name": "Conversation",
  "description": "Live conversation with the selected agent.",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:AgentChat",
  "inputs": {
    "agentTarget": { "kind": "object", "objectType": "platform:AgentDefinition" },
    "sessionTarget": { "kind": "object", "objectType": "platform:AgentSession" },
    "sessionId": { "kind": "scalar", "type": "string" },
    "agentId": { "kind": "scalar", "type": "string" },
    "artifact": { "kind": "json" }
  },
  "outputs": {
    "agentTarget": { "kind": "object", "objectType": "platform:AgentDefinition" },
    "sessionTarget": { "kind": "object", "objectType": "platform:AgentSession" },
    "sessionId": { "kind": "scalar", "type": "string" },
    "agentId": { "kind": "scalar", "type": "string" },
    "artifact": { "kind": "json" }
  },
  "data": {
    "candidates": { "source": { "type": { "kind": "PlatformObjectType", "id": "platform:AgentDefinition" } }, "read": "conversationCandidates", "params": {} },
    "history": { "source": { "object": { "input": "sessionTarget" } }, "read": "history", "params": {} },
    "reply": { "source": { "object": { "input": "sessionTarget" } }, "read": "reply", "params": {} },
    "taskSnapshot": { "source": { "object": { "input": "sessionTarget" } }, "read": "taskSnapshot", "params": {} },
    "taskProcess": { "source": { "object": { "input": "sessionTarget" } }, "read": "taskProcess", "params": {} },
    "runArtifacts": { "source": { "object": { "input": "sessionTarget" } }, "read": "runArtifacts", "params": {} }
  },
  "operations": {
    "createSession": { "operation": { "kind": "PlatformOperation", "id": "agents.createSession" }, "target": { "input": "agentTarget" } },
    "send": { "operation": { "kind": "PlatformOperation", "id": "agentSessions.send" }, "target": { "input": "sessionTarget" } },
    "answer": { "operation": { "kind": "PlatformOperation", "id": "agentSessions.answer" }, "target": { "input": "sessionTarget" } },
    "cancel": { "operation": { "kind": "PlatformOperation", "id": "agentSessions.cancel" }, "target": { "input": "sessionTarget" } }
  },
  "config": { "showHeader": true },
  "conversationEntry": {
    "target": { "kind": "id", "id": "<starting-agent-uuid>" }
  }
}
```

`before`、`position`、`taskId` 与 `runId` 不要写进 `params`：组件在读取时自行提供（加载更早消息、打开实时回复、展开的任务卡片，以及需要产物的那次运行）。`conversationEntry.target` 取 `{ "kind": "page-default" }`、`{ "kind": "id", "id": "…" }` 或 `{ "kind": "preset", "agentKind": "…" }`。

`projections/<preview-projection-uuid>.json`：

```json
{
  "name": "Artifact preview",
  "description": "Preview the artifact selected in the conversation.",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:AgentArtifactPreview",
  "inputs": { "artifact": { "kind": "json" } },
  "outputs": { "artifact": { "kind": "json" } },
  "data": {},
  "config": { "showHeader": true, "inline": true }
}
```

`projections/<tasks-projection-uuid>.json`：

```json
{
  "name": "All tasks",
  "description": "Conversation sessions from user and scheduled origins.",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:ObjectList",
  "inputs": {},
  "outputs": {},
  "data": {
    "rows": {
      "source": { "type": { "kind": "PlatformObjectType", "id": "platform:AgentSession" } },
      "read": "tasks",
      "params": {
        "origins": { "literal": ["user", "scheduled"] },
        "limit": { "literal": 20 }
      }
    }
  },
  "config": {
    "layout": "list",
    "subtitleField": "agentName",
    "statusField": "runningStatus",
    "searchable": true
  }
}
```

助手列表形状相同，改绑 `platform:AgentDefinition.conversationCandidates`，通常用紧凑列表布局。两个列表都用 `@choose`；面板代码拿不到原始行记录。

## 模板接线

给对话列一个确定的高度，并让对话与预览的 `.sdk-panel-member` 外壳撑满各自单元格（[布局](layout-and-page-header.md)）。`AgentChat`、`ObjectList` 或 `AgentPicker` 的外观用限定作用域的面板 CSS 复写（[用面板 CSS 覆盖官方组件外观](controls-and-guardrails.md#用面板-css-覆盖官方组件外观)）。

```css
.workbench {
  display: grid;
  grid-template-columns: 16rem minmax(0, 1fr) minmax(0, 1fr);
  height: 100%;
  min-height: 0;
}
.workbench > section,
.workbench > aside {
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}
.workbench .chat-column > .sdk-panel-member,
.workbench .preview-column > .sdk-panel-member {
  height: 100%;
  min-height: 0;
}
```

```html
<div id="app" class="workbench">
  <aside>
    <projection slot="agents" @choose="selectAgent"></projection>
    <projection slot="tasks" @choose="openTask"></projection>
  </aside>

  <section class="chat-column">
    <projection slot="chat">
      <template #header-actions="session">
        <sdk-button
          v-if="session.sessionId && session.hasInitialInstruction"
          @click="prepareSchedule(session)"
        >从会话创建定时任务</sdk-button>
      </template>
    </projection>
  </section>

  <section class="preview-column">
    <projection slot="preview"></projection>
  </section>
</div>
<projection v-if="scheduleCompose" slot="schedules"></projection>
```

`panels/conversation-workbench/panel.mjs`：

```js
import { mountPanel, usePanelContext } from "@ontomato/sdk/panel";

await mountPanel({
  setup() {
    const { instance } = usePanelContext();
    const scheduleCompose = instance.state.field("scheduleCompose");

    function selectAgent(agent) {
      instance.state.setState({ selectedAgent: agent, agent: agent.primaryKey, selectedSession: null, session: null, artifact: null });
    }
    function openTask(task) {
      instance.state.setState({ selectedSession: task, session: task.primaryKey, artifact: null });
    }
    async function prepareSchedule(session) {
      const instruction = await session.initialInstruction();
      instance.state.setState({
        scheduleValues: {
          "/task/title": session.title ?? "",
          "/agentId": session.agentId,
          "/instruction": instruction,
          "/task/enabled": true,
        },
        createdTask: null,
        createCancelled: null,
        scheduleCompose: "new",
      });
    }

    return { scheduleCompose, selectAgent, openTask, prepareSchedule };
  },
});
```

可编辑的定时任务默认值使用属主的字段指针。常用任务字段有 `/task/title`、`/agentId`、`/instruction`、`/task/frequency`、`/task/enabled`、`/task/description`、`/task/executorId`、`/task/coauthorIds`、`/task/timeZone` 与 `/task/notifyEmail`。`initialValues` 只提供可编辑的默认值，不隐藏也不锁定字段。在父面板中监听 `createdTask` 与 `createCancelled`，这次尝试被消费后清空 `scheduleValues`。

## 通用扩展点

编写前先读 `sdk read docs/components/AgentChat.md` 与 `AgentArtifactPreview.md`。尤其是：

- `#welcome` 与 `#conversation-empty` 定制首屏状态，不替换对话本身。
- `#message-actions` 渲染在回复底部，接收标准消息上下文（含运行与会话标识）。
- `#artifact-link` 定制 Markdown 产物卡片，`#artifact` 定制渲染出的正文。沿用平台渲染的产物写 `<component :is="scope.fallback.component" v-bind="scope.fallback.props" />`。
- `#artifact-actions` 接收 `{ artifact, title, caption? }`。自定义该插槽会替换宿主提供的产物动作组件；宿主动作够用时省略该插槽，`AgentChat` 与 `AgentArtifactPreview` 就会渲染已挂载对话提供的宿主组件。
- 在 `AgentChat` 上，`customInput(text) => boolean` 选出哪些用户消息使用 `#input`，该插槽接收 `{ inputId, text, queued, run, preparationFailed }`。应用已在行内渲染某个产物时，`inlineArtifactAlreadyShown(runId, path)` 可把对应 Markdown 产物链接缩成只显示标签。
- 两个组件都接受 `artifactRenderers`，按路径模式或扩展名覆盖正文渲染器。这些覆盖与对话判定函数都经放置处的运行期 `:values` 传入。`AgentArtifactPreview` 还可经 `:values` 接收可选回调 `continueConversation(message): Promise<void>`，供请求继续对话的渲染器使用；该回调由应用已声明的会话操作支撑。
- `#header-actions` 暴露当前会话 ID、助手 ID、标题、来源、是否有初始指令以及初始指令读取函数。
- 页面要为某个会话记住状态（如这段对话在编辑哪张草稿）时，用 `useAgentSessionState()`，平台随会话一起删除；不要按会话 ID 存进应用个人文件，那里的文件不随会话删除。能从会话产物重新画出来的预览图只放浏览器缓存。见 [RUNTIME.md](../RUNTIME.md#agent-session-state)。

## 从运行产物中选报告

`@run-complete` 对打开中的对话所观察到的每次运行发出一次 `{ sessionId, runId, ok, artifacts? }`；历史运行通过 history 读取。`runArtifacts({ runId })` 读取成功时返回该次运行的完整列表，没有产物时为 `[]`；读取失败时发出 `error` 且不带 `artifacts`。读取失败时保持当前选中。运行结果 `ok` 与产物能否读取互不相关。

做自动预览时，只考虑所选会话的完成事件，并按应用自己的报告约定挑选 `artifacts`。例如按 `createdAt` 与 `seq` 选出最新的 `report.md` 或 `report-*.md`，把共享的 `artifact` 状态设为 `{ sessionId, runId, path, title? }`。

要恢复历史报告，用 `before` 翻页读取所选会话的 `history`，列出其 `runs`；对每次相关运行在该会话上读取 `runArtifacts({ runId })`，并把读取失败呈现出来。把选中的报告目标交给 `AgentArtifactPreview`，由宿主按 `sessionId`、`runId` 与 `path` 解析。`latestRun` 只覆盖一次运行，不能据此确定会话的报告历史。

<a id="conversation-result-actions"></a>

## 报告预览与后续动作

要在报告预览（`outputs/reports/.../report.md`）标题栏提供“下载 PDF”，在 `AgentArtifactPreview` 投影上声明 `sessionTarget` 输入，并针对 `sessionTarget` 声明 `downloadReportPdf` 平台操作。要在报告、图表（`.chart.json`）与数据集（`.dataset.json`）预览上提供“钉到看板”，再声明无目标的 `pinToBoard` 操作（`{ "operation": { "kind": "PlatformOperation", "id": "personalBoards.pin" } }`，不写 `target`）：它只发送产物引用，由服务端核验产物、钉到用户的个人看板并打开该看板；其他文件预览时不显示。若当前智能体带有报告技能（读取 `AgentChat` 的只读输出 `reportSkill`），再通过 `AgentArtifactPreview` 的 `:values` 传入 `createPpt: message => chatRef.value?.component?.requestArtifactAction(message)`，标题栏即可与“下载 PDF”“钉到看板”并列出现“制作 PPT”。应用自有按钮同样调用对话投影 ref 的 `component.requestArtifactAction(message)`。只有需要额外或不同的呈现时，才自定义 `AgentArtifactPreview` 或 `AgentChat` 的 `#artifact-actions` 插槽：它会替换宿主的产物动作组件，因此不要把宿主按钮抄进去。详见 `sdk read docs/components/AgentArtifactPreview.md` 与 `sdk read docs/components/AgentChat.md`。

自定义 PPT 流程需要暂存封面文件时，把 `agentSessions.stageFile` 绑定到 `FileUploadControl` 投影，并在 `@uploaded` 中读取 `response.outcome.data.path`。这些报告写入只在正式发布的宿主中执行，候选预览中不能执行。

## 从会话创建定时任务

优先使用上文嵌套的定时任务面板。它已负责应用/目标选择、频率控件、校验、新建操作、取消与新建对象回执。父面板只提供由会话派生的 `initialValues`，并观察 `createdTask` / `createCancelled`。拿到 `createdTask` 后，按应用自己的导航规则回到对话或选中新建的任务。

只有页面需要明显不同的新建流程时，才单独使用 `ObjectForm`。此时显式绑定 `platform:Trigger.createForm` 与 `triggers.create` 操作；不要把定时任务面板的表单逻辑抄进面板代码。
