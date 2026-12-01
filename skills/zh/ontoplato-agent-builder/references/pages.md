# 页面与读命令

## 地址

| 地址 | 用途 |
| --- | --- |
| `/agents/settings` | 域内智能体列表（本体管理器等价路径 `/ontology/agents`）。 |
| `/agents/settings/<id>` | 指定智能体定义页。 |
| `/agents/settings/new` | 新建智能体页。 |

在答复中直接写站内路径链接，例如 `[客户助手](/agents/settings/<id>)`。

## 读取命令

| 命令 | 接口 | 返回内容 |
| --- | --- | --- |
| `list` | `GET /api/assistant/agent-definitions`（自动翻页） | `{"agents":[...]}`，含可见智能体的 `id`、`name`、`description`、`icon`、`enabled`。 |
| `get <id>` | `GET /api/assistant/agent-definitions/<id>` | 完整定义（含[表单](forms.md)中全部配置项）。 |
| `skills <id or draft>` | `GET /api/assistant/agent-skills?agentTarget=<id or draft>` | 当前调用人可为该智能体选择的技能目录。 |
| `models` | `GET /api/data-query/model-options` | 模型目录与默认模型（仅可选 `type: "chat"`）。 |
| `execution-users [keyword]` | `GET /api/data-query/platform/agent-execution/options` | `{"canSetExecutionUser":boolean,"users":[{"id":"...","name":"..."}]}`。 |

不在 `skills` 与 `models` 目录中的值会被校验拒绝，选型前务必先读目录。当 `canSetExecutionUser` 为 `false` 时，当前用户无权修改 `executionUserId`，应如实说明。

## 页面上下文

页面上下文中给出的选中项是智能体定义 ID（`:id`），不是名称；修改前直接 `get <id>`，不要按名称猜测。
