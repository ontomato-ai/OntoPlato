# Form and Direct Writes: `AssistantAgentInput`

Example of a complete agent definition:

```json
{
  "name": "Customer assistant",
  "description": "Answers questions about customers",
  "icon": null,
  "enabled": true,
  "publicationAccess": {"kind":"self"},
  "systemPrompt": "Answer follow-up questions from customer records. Include the latest contact date and flag missing records.",
  "engine": null,
  "modelSelection": {"modelId":null},
  "starterPrompts": ["Find customers we contacted recently"],
  "skills": [{"namespace": {"kind": "provider", "provider": "platform"}, "name": "ontoplato-query"}],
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
| `publicationAccess` | object | Creation only. Defaults to `{"kind":"self"}`. For explicit sharing use `{"kind":"domain"}` or `{"kind":"policy","policyId":"POLICY_ID"}` subject to caller permissions. |
| `enabled` | boolean | Whether available in conversations. |
| `systemPrompt` | string | The agent's own prompt. |
| `engine` | string or `null` | Execution engine ID. `null` follows the runtime's default engine (PI); defaults to `null` on create and stays unchanged when omitted on update. Only engines loaded by this deployment at its current startup can be chosen: the built-in `pi`, `codex`, `dsh`, and `claude-code` (loaded only when the site mounted its program), plus the `engineId` of execution engine adapters installed from the market; an ID that is not loaded is rejected (`The selected execution engine is not available in this deployment`). A changed engine applies only to conversations started afterwards; existing conversations keep their engine. |
| `modelSelection` | `{"modelId": string\|null, "reasoningLevel"?: string}` | A `ref` from `models`; `{"modelId":null}` follows the domain default model and reasoning level and takes no `reasoningLevel`. With a named model, `reasoningLevel` must be one of that model's `levels` (omit to send no reasoning parameters). |
| `skills` | array of `{namespace, name}` | Complete skill selection: copy entries verbatim from `skills`, send `[]` to clear, or omit on update to preserve stored skills. |
| `classNames` | string array | Ontology object classes it may query (data scope); empty means unrestricted. |
| `enabledMcpServiceIds` | UUID array | External MCP service IDs it may call; keep existing values unless asked to change them. |
| `starterPrompts` | string array | Conversation starters. Supply the full desired list or `[]` to clear it. |
| `sortOrder` | integer | Display order. Defaults to `0` on creation and stays unchanged when omitted on update. |
| `executionUserId` | string or `null` | Default execution identity for automated/unattended runs (a real enabled user of the current domain, not a role or credential; defaults to `null` on create, omitted on update keeps the stored value). |

Supply `name`, `description`, `icon`, `enabled`, `systemPrompt` and `skills` on creation. For updates supply only changed fields and pass the ID as a command argument. See [protected skills and execution identity rules](../SKILL.md#protected-skills-and-execution-identity-rules).

## Live page targets and operations inside the platform

General live page tool behavior (`present`, `fill_form`, `page_action`), unsaved-edit guards, and confirmation rules belong to `ontoplato-page-operator`. Page-specific targets, members, and operations for Agent Settings are:

- **Create or edit**. Use the [page addresses](pages.md#addresses) to locate the form. Call `fill_form({ member: "form", values })` with changed fields only. For a requested save, invoke `page_action({ operation: "form.save" })`. Leave preview-only edits as a draft.
- **Delete**. Open the target detail and check the selected ID in the snapshot before invoking the declared `remove.delete` operation. Stop and explain any mismatch.

To validate a complete definition before handing over the form, call `POST $ONTOMATO_WORKBENCH_URL/api/assistant/agent-definitions/validate` with `{target:{objectType:"platform:AgentDefinition", id?}, form}` (include `id` for edits and omit `skills` when not changing skills; send `tk` or `X-API-Key` at the service root, or `X-Ontomato-Callback-Credential` + `X-Ontomato-Run-Id` at the run callback base). HTTP 204 means validation passed; saving the live form still belongs to the page.

## Direct writes

Inside the platform the script uses the current run’s workbench callback and identity. Outside it, follow [Connection and CLI](../SKILL.md#connection-and-cli).

```sh
node <this-skill>/scripts/page.mjs create @tmp/agent.json        # POST /api/assistant/agent-definitions
node <this-skill>/scripts/page.mjs update <id> @tmp/changes.json # PUT /api/assistant/agent-definitions/<id>
node <this-skill>/scripts/page.mjs delete <id>                    # DELETE /api/assistant/agent-definitions/<id>
```

`create` supplies a fresh UUID as the idempotency key (the `Idempotency-Key` request header) on every call. When calling `POST /api/assistant/agent-definitions` directly instead of through the script, that header must be a UUID; a missing or non-UUID value is rejected with only `400 INVALID_REQUEST` (`Invalid request`), without saying which part is wrong. `update` reads the stored definition and fills in fields required by the save API. To change only conversation starters, put `{"starterPrompts":["Which customers need a follow-up?"]}` in `changes.json`. The service keeps existing skills if omitted. Both commands print the saved definition. `delete` removes by ID and prints `ok` on success.
