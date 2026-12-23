# 表单与直接写入：`AssistantAgentInput`

智能体定义完整字段示例：

```json
{
  "name": "客户助手",
  "description": "回答客户相关业务问题",
  "icon": null,
  "enabled": true,
  "publicationAccess": {"kind":"self"},
  "systemPrompt": "根据客户记录回答跟进问题，注明最近跟进的时间，缺少记录时如实说明。",
  "engine": null,
  "modelSelection": {"modelId":null},
  "starterPrompts": ["查找最近跟进的客户"],
  "skills": [{"namespace": {"kind": "provider", "provider": "platform"}, "name": "ontoplato-query"}],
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
| `publicationAccess` | 对象 | 仅新建使用。默认 `{"kind":"self"}`。明确要求共享时可用 `{"kind":"domain"}` 或 `{"kind":"policy","policyId":"策略ID"}`，由平台鉴权。 |
| `enabled` | 布尔 | 是否在对话中可用。 |
| `systemPrompt` | 字符串 | 智能体专属提示词。 |
| `engine` | 字符串或 `null` | 执行引擎标识。`null` 跟随运行时默认引擎（PI），新建默认 `null`，更新时省略保留原值。只能选本部署本次启动已加载的引擎：内置的 `pi`、`codex`、`dsh`、`claude-code`（现场挂载了程序时才加载），以及从市场安装的执行引擎适配器的 `engineId`；未加载的标识会被拒绝（`The selected execution engine is not available in this deployment`）。改了引擎只对之后新开的对话生效，已有对话继续用原来的引擎。 |
| `modelSelection` | `{"modelId": string\|null, "reasoningLevel"?: string}` | `ref` 取自 `models`；`{"modelId":null}` 跟随域默认模型与推理级别且不带 `reasoningLevel`。指定模型时，`reasoningLevel` 须在该模型 `levels` 内，省略则不传推理参数。 |
| `skills` | `{namespace, name}` 数组 | 完整技能选择：从 `skills` 目录原样拷贝，传 `[]` 清空，更新时省略则保留已存技能。 |
| `classNames` | 字符串数组 | 允许查询的本体对象类（数据范围），空表示不限。 |
| `enabledMcpServiceIds` | UUID 数组 | 允许调用的外部 MCP 服务 ID；未要求改动时保持原值。 |
| `starterPrompts` | 字符串数组 | 对话开场问题。替换时提供完整列表，传 `[]` 清空。 |
| `sortOrder` | 整数 | 列表排序号，更新时省略保留原值，新建默认 `0`。 |
| `executionUserId` | 字符串或 `null` | 自动化/无人值守运行默认身份（须为当前域已启用的真实用户，不是角色或凭据，新建默认 `null`，更新时省略保留原值）。 |

新建时提供 `name`、`description`、`icon`、`enabled`、`systemPrompt` 和 `skills`。修改只给变更字段，目标 ID 放在命令参数里。技能可见范围与执行身份见[受保护技能与执行身份规则](../SKILL.md#受保护技能与执行身份规则)。

## 平台内实时页面入口与操作

实时页面工具（`present`、`fill_form`、`page_action`）的通用交互、未保存保护与确认边界遵循 `ontoplato-page-operator` 技能。本页专用路径、成员与操作如下：

- **新建或编辑**。按[页面地址](pages.md#地址)定位，`fill_form({ member: "form", values })` 只填变动字段。要求保存时调用 `page_action({ operation: "form.save" })`。只要求预览时保留草稿。
- **删除**。打开目标详情页，核对快照中的选中项后调用页面已声明的 `remove.delete`。若选中项与目标不符，停止并说明。

如需在交回表单前校验完整定义，可请求 `POST $ONTOMATO_WORKBENCH_URL/api/assistant/agent-definitions/validate`（请求体 `{target:{objectType:"platform:AgentDefinition", id?}, form}`，编辑时附带 `id` 且不改技能时省略 `skills`；服务根路径带 `tk` 或 `X-API-Key`，运行回调基址带 `X-Ontomato-Callback-Credential` 与 `X-Ontomato-Run-Id`）。HTTP 204 表示校验通过；实时表单的保存仍归页面负责。

## 直接写入

平台内脚本沿用当前运行的工作台回调和身份。平台外按[连接方式](../SKILL.md#连接方式与-cli)配置。

```sh
node <this-skill>/scripts/page.mjs create @tmp/agent.json        # POST /api/assistant/agent-definitions
node <this-skill>/scripts/page.mjs update <id> @tmp/changes.json # PUT /api/assistant/agent-definitions/<id>
node <this-skill>/scripts/page.mjs delete <id>                    # DELETE /api/assistant/agent-definitions/<id>
```

`create` 每次自动附加一个新的 UUID 作为幂等键（请求头 `Idempotency-Key`）。不经脚本直接调用 `POST /api/assistant/agent-definitions` 时，这个请求头必须是 UUID，缺失或不是 UUID 的值会被拒，只返回 `400 INVALID_REQUEST`（`Invalid request`），不指出是哪一项。`update` 读取原定义并补齐保存接口需要的字段。例如只改开场问题时，`changes.json` 写 `{"starterPrompts":["有哪些客户需要回访？"]}`。省略的技能由服务端保留。两条命令均返回已保存的定义。`delete` 按 ID 删除，成功后输出 `ok`。
