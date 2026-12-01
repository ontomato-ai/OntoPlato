---
name: ontoplato-agent-builder
description: 创建和编辑 OntoPlato 智能体定义（提示词、模型、技能、可访问对象类、外部 MCP 服务与默认自动化执行身份），支持平台内实时页面工具与平台外 CLI 直接写入。
compatibility: 需要 Node.js 24 或更高版本。平台内使用宿主注入的服务地址与凭据；平台外设置 ONTOMATO_URL 与 ONTOMATO_TK 或 ONTOMATO_API_KEY。
---

# 智能体配置

智能体设置页管理当前域内的全部智能体定义（本体管理器产品层共用同一页面）：`/agents/settings`（或 `/ontology/agents`）为列表页，`/agents/settings/<id>` 为单个智能体，`/agents/settings/new` 用于新建。单个定义包含以下字段：

| 字段 | 含义 |
| --- | --- |
| `name`、`description`、`icon` | 列表标识信息；`description` 为单行说明。 |
| `enabled` | 是否允许在对话中使用。 |
| `systemPrompt` | 智能体专属提示词：角色、能力选用口径与答复格式。 |
| `modelSelection` | `{"modelId":"<provider>/<model>","reasoningLevel":"low"}`（来自 `models`，级别须在该模型 `levels` 内，省略则不传）；`{"modelId":null}` 跟随域默认模型与级别。 |
| `skills` | 智能体技能清单，每项 `{namespace, name}` 原样取自 `skills` 目录。传入数组会整组替换，`[]` 清空，更新时省略则保留已存技能。 |
| `classNames` | 允许查询的本体对象类；空数组表示不限制。 |
| `enabledMcpServiceIds` | 允许调用的外部 MCP 服务 ID 数组。 |
| `sortOrder` | 列表排序号。 |
| `executionUserId` | 仅用于无用户在场的自动化/后台运行默认执行身份（默认 `null`）；交互式对话始终继承当前登录用户权限。 |

实时页面表单只填写本次要求改动的字段；平台外 CLI 直接写入需提交完整定义（详见[表单与直接写入](references/forms.md)）。选择模型或技能前先查 `models` 与 `skills` 目录；名称、描述与提示词使用用户语言编写。

部分受保护技能（如 `selectionScope: "system-only"`）对无权查看的调用方隐藏。若目标智能体持有此类技能，携带 `skills` 字段的更新请求会整体被拒（且不透露技能名）；除非用户明确要求改技能，更新时务必省略 `skills`。

仅域治理管理员可设置 `executionUserId`（通过 `execution-users` 返回的 `canSetExecutionUser` 判断）：非管理员尝试增删改该字段会返回 403；指定用户停用、删除或离开本域后，自动化运行会明确失败而非回退到当前读者。

## 命令

从工作区根目录执行（`<this-skill>` 指本 `SKILL.md` 所在目录）：

```sh
node <this-skill>/scripts/page.mjs list
node <this-skill>/scripts/page.mjs get <id>
node <this-skill>/scripts/page.mjs skills '<id or draft>'
node <this-skill>/scripts/page.mjs models
node <this-skill>/scripts/page.mjs execution-users [keyword]
```

读命令与页面地址见[页面与读命令](references/pages.md)，表单字段与直接写入见[表单与直接写入](references/forms.md)，常见步骤见[常见做法](references/tasks.md)。

## 新建、编辑与删除

- **平台内实时页面**：使用 `present`、`fill_form`、`page_action` 操作实时表单；仅填写要求变动的字段并留待用户审阅，仅在用户要求时调用 `page_action` 保存。
- **平台后台/委派运行（无页面工具）**：不提供无页面的写回调，向用户或委派方返回目标 ID 与结构化修改/删除提案。
- **平台外直连**：使用[直接写入命令](references/forms.md#平台外直接写入)（`create`、`update`、`delete`）。

## 当前页上下文与链接

当前页上下文中的选中项是智能体定义 ID（`/agents/settings/<id>` 中的 `:id`），不是显示名称，修改前务必先 `get <id>`。站内链接直接写路径，如 `[客户助手](/agents/settings/<id>)`。
