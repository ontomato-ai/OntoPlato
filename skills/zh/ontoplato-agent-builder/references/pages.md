# 页面与读命令

## 地址

| 地址 | 用途 |
| --- | --- |
| `/agents/settings` | 域内智能体列表（本体管理器等价路径 `/ontology/agents`）。 |
| `/agents/settings/<id>` | 单个智能体定义页，`:id` 为定义 ID。 |
| `/agents/settings/new` | 新建智能体页，初始无选中项。 |

在答复中直接写站内路径链接，例如 `[客户助手](/agents/settings/<id>)`，平台会在对话旁打开。

## 读取命令

| 命令 | 接口 | 返回内容 |
| --- | --- | --- |
| `list` | `GET /api/assistant/agent-definitions`（自动沿 `nextCursor` 翻页） | `{"agents":[...]}`，含当前调用方可见智能体的 `id`、`name`、`description`、`icon`、`enabled`。 |
| `get <id>` | `GET /api/assistant/agent-definitions/<id>` | 完整定义（含 `id` 及[表单](forms.md)中全部配置项）。 |
| `skills <id or draft>` | `GET /api/assistant/agent-skills?agentTarget=<id or draft>` | `{"skills":[{"skill":{"namespace":...,"name":...},"title":"...","description":"..."}]}`，当前调用方可见的可选技能目录。 |
| `models` | `GET /api/data-query/model-options` | `{"models":[{"ref":"<provider>/<model>","name":"...","type":"chat",...}],"defaultModelId":...,"embeddingModelId":...}`。 |
| `execution-users [keyword]` | `GET /api/data-query/platform/agent-execution/options` | `{"canSetExecutionUser":boolean,"users":[{"id":"...","name":"..."}]}`，供域治理管理员选择的本域已启用真实成员。 |

- `skills` 与 `models` 是页面提供的合法目录，不在目录中的值会被校验拒绝；模型仅可选 `type: "chat"`。
- 当 `execution-users` 返回 `canSetExecutionUser: false` 时，当前用户无权修改 `executionUserId` 且 `users` 为空，应如实说明而非猜测或推荐用户。
- `get` 返回完整定义（含 `id`）；直接写入更新时需去掉 `id` 且不回传只读值。`get` 仅返回当前调用方可见的技能，因此不改技能时务必省略 `skills`。

## 页面上下文

消息附带的当前页选中项是智能体定义 ID（`/agents/settings/<id>` 中的 `:id`），不是显示名称；名称可能重名或随语言变化，修改前务必直接 `get <id>`。在 `/agents/settings` 或 `/agents/settings/new` 上无选中项，应先询问用户或用 `list` 按 ID 定位。
