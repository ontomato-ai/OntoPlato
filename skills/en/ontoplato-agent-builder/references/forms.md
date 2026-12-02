# Form and Direct Writes: `AssistantAgentInput`

Example of a complete agent definition:

```json
{
  "name": "Customer assistant",
  "description": "Answers questions about customers",
  "icon": null,
  "enabled": true,
  "systemPrompt": "You are ...",
  "modelSelection": {"modelId": "openai/gpt-4.1"},
  "skills": [{"namespace": {"kind": "provider", "provider": "platform"}, "name": "ontoplato-report"}],
  "classNames": ["Customer"],
  "enabledMcpServiceIds": [],
  "sortOrder": 0,
  "executionUserId": null
}
```

| Field | Type | Meaning |
| --- | --- | --- |
| `name` | non-empty string | Name in the list. |
| `description` | string | One-line description shown in the list. |
| `icon` | string or `null` | Icon key. |
| `enabled` | boolean | Whether available in conversations. |
| `systemPrompt` | string | The agent's own prompt. |
| `modelSelection` | `{"modelId": string\|null, "reasoningLevel"?: string}` | A `ref` from `models`; `{"modelId":null}` follows the domain default model and reasoning level and takes no `reasoningLevel`. With a named model, `reasoningLevel` must be one of that model's `levels` (omit to send no reasoning parameters). |
| `skills` | array of `{namespace, name}` | Complete skill selection: copy entries verbatim from `skills`, send `[]` to clear, or omit on update to preserve stored skills. |
| `classNames` | string array | Ontology object classes it may query (data scope); empty means unrestricted. |
| `enabledMcpServiceIds` | UUID array | External MCP service IDs it may call; keep existing values unless asked to change them. |
| `sortOrder` | integer | Order in the list; omit on update to keep the stored value, defaults to `0` on create. |
| `executionUserId` | string or `null` | Default execution identity for automated/unattended runs (a real enabled user of the current domain, not a role or credential; defaults to `null` on create, omitted on update keeps the stored value). |

A direct CLI update sends the complete definition: run `get <id>`, edit the copy in `work/`, keep unchanged fields intact, and remove `id`. `name`, `description`, `icon`, `enabled`, and `systemPrompt` are required; omitted `classNames`, `enabledMcpServiceIds`, and `modelSelection` take their defaults (`[]`, `[]`, and domain default model); omitting `skills` keeps stored skills. Every selected model and skill must exist in the catalogs. See [SKILL.md](../SKILL.md#protected-skills-and-execution-identity-rules) for protected skills and `executionUserId` permission rules.

## Live page targets and operations inside the platform

General live page tool behavior (`present`, `fill_form`, `page_action`), unsaved-edit guards, and confirmation rules belong to `ontoplato-page-operator`. Page-specific targets, members, and operations for Agent Settings are:

- **Create / edit**: use `present` to open `/agents/settings/new` or `/agents/settings/<id>` (equivalent under `/ontology/agents`), call `fill_form({ member: "form", values })` with only changed fields and leave the form visible for review, and call `page_action({ operation: "form.save" })` when asked to save.
- **Delete**: call `present({ target: "/agents/settings", state: { mode: "edit", selected: { className: "platform:AgentDefinition", primaryKey: id } } })`, verify `current.target.state.selected.primaryKey === id` in the returned snapshot (stop and report if missing or pointing to a different agent), and then call `page_action({ operation: "remove.delete" })`.

To validate a complete definition before handing over the form, call `POST $ONTOMATO_WORKBENCH_URL/api/assistant/agent-definitions/validate` with `{target:{objectType:"platform:AgentDefinition", id?}, form}` (include `id` for edits and omit `skills` when not changing skills; send `tk` or `X-API-Key` at the service root, or `X-Ontomato-Callback-Credential` + `X-Ontomato-Run-Id` at the run callback base). HTTP 204 means validation passed; saving the live form still belongs to the page.

## Direct writes

Outside the platform, set `ONTOMATO_URL` to the workbench base URL and set either `ONTOMATO_TK` (`tk` header) or `ONTOMATO_API_KEY` (`X-API-Key` header):

```sh
node <this-skill>/scripts/page.mjs create @work/agent.json        # POST /api/assistant/agent-definitions
node <this-skill>/scripts/page.mjs update <id> @work/agent.json   # PUT  /api/assistant/agent-definitions/<id>
node <this-skill>/scripts/page.mjs delete <id>                    # DELETE /api/assistant/agent-definitions/<id>
```

`create` attaches its own idempotency key, `update` submits the complete definition file as given, and `delete` removes by ID and prints `ok` (`create`/`update` print the returned definition). Platform background or delegated runs without page tools cannot write agent definitions directly; return the target ID and a structured proposal instead.
