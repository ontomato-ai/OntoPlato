# 表单与直接写入：`AssistantAgentInput`

智能体定义完整字段示例：

```json
{
  "name": "客户助手",
  "description": "回答客户相关业务问题",
  "icon": null,
  "enabled": true,
  "systemPrompt": "你是...",
  "modelSelection": {"modelId": "openai/gpt-4.1"},
  "skills": [{"namespace": {"kind": "provider", "provider": "platform"}, "name": "ontoplato-report"}],
  "classNames": ["Customer"],
  "enabledMcpServiceIds": [],
  "sortOrder": 0,
  "executionUserId": null
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `name` | 非空字符串 | 列表名称。 |
| `description` | 字符串 | 列表单行说明。 |
| `icon` | 字符串或 `null` | 图标键。 |
| `enabled` | 布尔 | 是否在对话中可用。 |
| `systemPrompt` | 字符串 | 智能体提示词。 |
| `modelSelection` | `{"modelId": string\|null, "reasoningLevel"?: string}` | `ref` 取自 `models`；`{"modelId":null}` 跟随域默认模型与推理级别且不带 `reasoningLevel`。 |
| `skills` | `{namespace, name}` 数组 | 完整技能选择：从 `skills` 目录原样拷贝，传 `[]` 清空，更新时省略则保留已存选择。 |
| `classNames` | 字符串数组 | 允许查询的对象类，空表示不限。 |
| `enabledMcpServiceIds` | UUID 数组 | 外部 MCP 服务 ID。 |
| `sortOrder` | 整数 | 排序号，新建默认 0。 |
| `executionUserId` | 字符串或 `null` | 自动化/无人值守运行默认身份（默认 `null`），更新时省略保留原值。 |

平台外 CLI 更新须提交完整定义：先 `get` 再编辑副本、去掉 `id`、不改技能时省略 `skills`。`name`、`description`、`icon`、`enabled`、`systemPrompt` 为必填；所选模型与技能必须在目录中存在。

## 平台内实时页面编辑

使用 `present({ target: "/agents/settings/new" })` 新建或 `present({ target: "/agents/settings/<id>" })` 编辑（`/ontology/agents` 下路径等价）。调用 `fill_form({ member: "form", values })` 只填改动字段并留待审阅；用户要求保存时调用 `page_action({ operation: "form.save" })`。

删除时调用 `present({ target: "/agents/settings", state: { mode: "edit", selected: { className: "platform:AgentDefinition", primaryKey: id } } })`，核对页面快照中 `current.target.state.selected.primaryKey === id` 后再调用 `page_action({ operation: "remove.delete" })`。

如需提交前校验完整定义，可调用 `POST $ONTOMATO_WORKBENCH_URL/api/assistant/agent-definitions/validate`（体 `{target:{objectType:"platform:AgentDefinition", id?}, form}`），HTTP 204 表示校验通过。

## 平台外直接写入

设置 `ONTOMATO_URL` 为工作台根地址并配 `ONTOMATO_TK` 或 `ONTOMATO_API_KEY`：

```sh
node <this-skill>/scripts/page.mjs create @work/agent.json        # POST /api/assistant/agent-definitions
node <this-skill>/scripts/page.mjs update <id> @work/agent.json   # PUT  /api/assistant/agent-definitions/<id>
node <this-skill>/scripts/page.mjs delete <id>                    # DELETE /api/assistant/agent-definitions/<id>
```

无页面工具的平台后台/委派运行不能直接写智能体定义，请返回目标 ID 与结构化提案。
