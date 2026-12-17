# Pages and Read Commands

## Addresses

| Address | What it opens |
| --- | --- |
| `/agents/settings` | Domain agent list (equivalent path `/ontology/agents` in Ontology Manager). |
| `/agents/settings/detail?selected=<id>` | Agent detail. `selected` is the definition ID. |
| `/agents/settings/detail?creating=true` | Creation form. The first save creates the agent. |

Use site-relative links such as `[Customer assistant](/agents/settings/detail?selected=<id>)`.

## Read commands

| Command | Interface | Returns |
| --- | --- | --- |
| `list` | `GET /api/assistant/agent-definitions` (follows `nextCursor` automatically) | `{"agents":[...]}` containing `id`, `name`, `description`, `icon`, and `enabled` for all summaries visible to the caller. |
| `get <id>` | `GET /api/assistant/agent-definitions/<id>` | Full definition, including `id` and every configuration field in [forms](forms.md). |
| `skills <id or draft>` | `GET /api/assistant/agent-skills?agentTarget=<id or draft>` | `{"skills":[{"skill":{"namespace":...,"name":...},"title":"...","description":"..."}]}` — selectable skills visible to this caller for the target or new agent. |
| `models` | `GET /api/data-query/model-options` | `{"models":[{"ref":"<provider>/<model>","name":"...","type":"chat",...}],"defaultModelId":...,"embeddingModelId":...}`. |
| `execution-users [keyword]` | `GET /api/data-query/platform/agent-execution/options` | `{"canSetExecutionUser":boolean,"users":[{"id":"...","name":"..."}]}` — enabled real domain users selectable by a domain governance administrator. |

- `skills` and `models` are the authoritative catalogs; values outside them fail validation, and only `type: "chat"` models may be selected.
- When `execution-users` returns `canSetExecutionUser: false`, the caller cannot change `executionUserId` and `users` is empty — state this plainly instead of proposing a user.
- `get` only shows skills visible to the caller. Omit `skills` unless changing them.

## Page context

Use the selected agent ID from the page. With no selection, use `list` and ask the user only if multiple candidates remain indistinguishable.
