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
| `systemPrompt` | 字符串 | 智能体专属提示词。 |
| `modelSelection` | `{"modelId": string\|null, "reasoningLevel"?: string}` | `ref` 取自 `models`；`{"modelId":null}` 跟随域默认模型与推理级别且不带 `reasoningLevel`。指定模型时，`reasoningLevel` 须在该模型 `levels` 内，省略则不传推理参数。 |
| `skills` | `{namespace, name}` 数组 | 完整技能选择：从 `skills` 目录原样拷贝，传 `[]` 清空，更新时省略则保留已存技能。 |
| `classNames` | 字符串数组 | 允许查询的本体对象类（数据范围），空表示不限。 |
| `enabledMcpServiceIds` | UUID 数组 | 允许调用的外部 MCP 服务 ID；未要求改动时保持原值。 |
| `sortOrder` | 整数 | 列表排序号；更新时省略保留原值，新建默认 `0`。 |
| `executionUserId` | 字符串或 `null` | 自动化/无人值守运行默认身份（须为当前域已启用的真实用户，不是角色或凭据，新建默认 `null`，更新时省略保留原值）。 |

平台外 CLI 更新须提交完整定义：先执行 `get <id>`，在 `work/` 中编辑副本、保持未改动字段不变并去掉 `id`。`name`、`description`、`icon`、`enabled`、`systemPrompt` 为必填；省略 `classNames`、`enabledMcpServiceIds`、`modelSelection` 时分别取默认值（`[]`、`[]`、域默认模型）；省略 `skills` 保留已存技能。所选模型与技能必须存在于目录中。受保护技能与 `executionUserId` 权限规则见 [SKILL.md](../SKILL.md#受保护技能与执行身份规则)。

## 平台内实时页面入口与操作

实时页面工具（`present`、`fill_form`、`page_action`）的通用交互、未保存保护与确认边界遵循 `ontoplato-page-operator` 技能。本页专用路径、成员与操作如下：

- **新建 / 编辑**：`present` 打开 `/agents/settings/new` 或 `/agents/settings/<id>`（`/ontology/agents` 下路径等价），通过 `fill_form({ member: "form", values })` 仅填写变动字段并留待用户审阅；用户要求保存时调用 `page_action({ operation: "form.save" })`。
- **删除**：调用 `present({ target: "/agents/settings", state: { mode: "edit", selected: { className: "platform:AgentDefinition", primaryKey: id } } })`，核对返回快照中 `current.target.state.selected.primaryKey === id`（若未命中或落到其他智能体则停止并说明），确认一致后调用 `page_action({ operation: "remove.delete" })`。

如需在交回表单前校验完整定义，可请求 `POST $ONTOMATO_WORKBENCH_URL/api/assistant/agent-definitions/validate`（请求体 `{target:{objectType:"platform:AgentDefinition", id?}, form}`，编辑时附带 `id` 且不改技能时省略 `skills`；服务根路径带 `tk` 或 `X-API-Key`，运行回调基址带 `X-Ontomato-Callback-Credential` 与 `X-Ontomato-Run-Id`）。HTTP 204 表示校验通过；实时表单的保存仍归页面负责。

## 平台外直接写入

设置 `ONTOMATO_URL` 为工作台根地址，并设置 `ONTOMATO_TK`（`tk` 头）或 `ONTOMATO_API_KEY`（`X-API-Key` 头）之一：

```sh
node <this-skill>/scripts/page.mjs create @work/agent.json        # POST /api/assistant/agent-definitions
node <this-skill>/scripts/page.mjs update <id> @work/agent.json   # PUT  /api/assistant/agent-definitions/<id>
node <this-skill>/scripts/page.mjs delete <id>                    # DELETE /api/assistant/agent-definitions/<id>
```

`create` 自动携带幂等键，`update` 原样提交文件中的完整定义，`delete` 按 ID 删除并输出 `ok`（`create`/`update` 输出返回定义）。平台后台/委派运行在无页面工具时不可直接写智能体定义，请返回目标 ID 与结构化修改或删除提案。
