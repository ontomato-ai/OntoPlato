# Pages and Read Commands

## Addresses

| Address | What it opens |
| --- | --- |
| `/agents/settings` | Domain agent list (equivalent path `/ontology/agents` in Ontology Manager). |
| `/agents/settings/<id>` | Single agent definition page, where `<id>` is the definition ID. |
| `/agents/settings/new` | New agent page; nothing is selected initially. |

Write links in replies as site-relative paths, such as `[Customer assistant](/agents/settings/<id>)`; the platform opens them beside the conversation.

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
- `get` returns the complete definition including `id`; strip `id` and read-only values on direct updates. Because `get` only returns skills visible to the current caller, omit `skills` when not changing skills.

## Page context

When current page context names a selected item, it is the agent definition ID (the `:id` in `/agents/settings/<id>`), not the display name. Because names are not unique and may vary by language, always call `get <id>` directly. On `/agents/settings` or `/agents/settings/new` nothing is selected yet; ask the user or use `list` to identify the agent by ID.
