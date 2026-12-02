---
name: ontoplato-agent-builder
description: 创建和编辑 OntoPlato 智能体定义（提示词、模型、技能、可访问对象类、外部 MCP 服务与默认自动化执行身份），支持平台内实时页面操作与平台外 CLI 直接写入。
compatibility: 需要 Node.js 24+。平台内自动使用宿主注入地址与凭据；平台外设置 ONTOMATO_URL 与 ONTOMATO_TK 或 ONTOMATO_API_KEY。
---

# 智能体配置

智能体设置页管理当前域内的全部智能体定义（本体管理器产品层共用同一页面）：`/agents/settings`（或 `/ontology/agents`）为列表页，`/agents/settings/<id>` 为单个智能体，`/agents/settings/new` 用于新建。

## 连接方式与 CLI

从工作区根目录运行 `node <this-skill>/scripts/page.mjs <command>`（`<this-skill>` 指本 `SKILL.md` 所在目录）。脚本自动适配连接：平台内使用宿主注入的服务地址与凭据，平台外读取 `ONTOMATO_URL`（工作台根地址）与 `ONTOMATO_TK` 或 `ONTOMATO_API_KEY`（二选一）。

```sh
node <this-skill>/scripts/page.mjs list
node <this-skill>/scripts/page.mjs get <id>
node <this-skill>/scripts/page.mjs skills '<id or draft>'
node <this-skill>/scripts/page.mjs models
node <this-skill>/scripts/page.mjs execution-users [keyword]
```

读命令与页面地址见[页面与读命令](references/pages.md)，表单字段、校验与直接写入命令见[表单与直接写入](references/forms.md)，常见步骤见[常见做法](references/tasks.md)。

## 字段规范

| 字段 | 含义 |
| --- | --- |
| `name`、`description`、`icon` | 列表标识信息；`description` 为单行说明。 |
| `enabled` | 是否允许在对话中使用。 |
| `systemPrompt` | 智能体专属提示词：角色、不同问题选用的能力以及答复格式。 |
| `modelSelection` | `{"modelId":"<provider>/<model>","reasoningLevel":"low"}`（取自 `models` 中的 `type: "chat"` 模型，级别须在该模型 `levels` 内，省略则不传推理参数）；`{"modelId":null}` 跟随域默认模型与推理级别且不带 `reasoningLevel`。 |
| `skills` | 智能体技能清单，每项 `{namespace, name}` 原样取自 `skills` 目录。传入数组会整组替换，`[]` 清空，更新时省略则保留已存技能。 |
| `classNames` | 允许查询的本体对象类（数据范围）；空数组表示不限制。 |
| `enabledMcpServiceIds` | 允许调用的外部 MCP 服务 ID 数组。 |
| `sortOrder` | 列表排序号。 |
| `executionUserId` | 仅用于无用户在场的自动化/后台运行的默认执行身份（默认 `null`）；交互式对话始终继承当前登录用户权限。 |

选择模型或技能前务必先查 `models` 与 `skills` 目录；名称、描述与提示词使用用户语言编写。实时页面表单只填写本次要求改动的字段；平台外 CLI 更新须提交完整定义（详见[表单与直接写入](references/forms.md)）。

### 受保护技能与执行身份规则

- **受保护技能**：部分技能（如 `selectionScope: "system-only"`）对无权查看的调用方隐藏；页面、`get` 与目录只返回当前调用方可见的技能。若目标智能体持有不可见技能，任何携带 `skills` 字段的更新请求都会整体被拒（同请求其他字段也不会写入，且报错不透露技能名）。除非用户明确要求调整技能，更新时务必省略 `skills`；若明确改技能被拒，应按属主提示告知需由能查看完整技能清单的人操作，绝不要把 `get` 返回的子集回传绕过。
- **默认自动化执行身份（`executionUserId`）**：仅域治理管理员可增、删、改该字段（以 `execution-users` 返回的 `canSetExecutionUser` 为准）；其他编辑者尝试改动会被 403 拒绝，省略该字段或保留原值则正常通过，新建默认写 `null`。若配置的成员后续停用、删除或离开本域，自动化运行会明确失败，绝不回退到当前读者。

## 新建、编辑与删除

- **新建权限前提**：新建智能体定义要求调用方所属角色持有 `AGENT` 的 `CREATE` 对象授权；若收到 `403 CREATE_FORBIDDEN`，请先按 `ontoplato-permission` 技能通过对象规则接口（`postType=3`，`POST /authorization/policies/entries:grant`）或权限页 `/governance/policies` 为角色授予 `AGENT` `CREATE`。
- **平台内实时页面**：遵循 `ontoplato-page-operator` 技能操作实时智能体设置页；本页具体入口、表单成员名（`form`）与操作名（`form.save`、`remove.delete`）见[表单与直接写入](references/forms.md)。
- **平台后台/委派运行（无页面工具）**：不提供无页面的写回调，向用户或委派方返回目标 ID 与结构化修改或删除提案。
- **平台外直连**：使用 `scripts/page.mjs` 的[直接写入命令](references/forms.md#平台外直接写入)（`create`、`update`、`delete`）。

## 当前页上下文与链接

当前页上下文给出的选中项是智能体定义 ID（`/agents/settings/<id>` 中的 `:id`），不是显示名称；修改前先执行 `get <id>`，不要按名称猜测（`/agents/settings` 与 `/agents/settings/new` 无选中项）。站内链接直接写路径，如 `[客户助手](/agents/settings/<id>)`。
