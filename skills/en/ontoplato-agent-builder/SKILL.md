---
name: ontoplato-agent-builder
description: Create or update an OntoPlato agent for a business task, including prompts, conversation starters, execution engine, model, skills, data scope, external MCP services and automation identity.
compatibility: Requires Node.js 24+. Inside the platform the runtime injects service URLs and credentials; outside it, set ONTOMATO_URL with ONTOMATO_TK or ONTOMATO_API_KEY.
---

# Agent Builder

Check whether an existing agent already serves the task. For a change in wording, conversation starters or capabilities, edit the relevant settings. Create a separate agent when its responsibilities, audience or data scope warrant one. Derive the prompt and skills from the user’s goal. Ask only about unresolved business choices that affect the result.

## Connection and CLI

Run `node <this-skill>/scripts/page.mjs <command>` from the workspace root (where `<this-skill>` is the directory containing this `SKILL.md`). The script adapts connections automatically: inside the platform it uses host-injected URLs and credentials; outside the platform it reads `ONTOMATO_URL` (the workbench base URL) and either `ONTOMATO_TK` or `ONTOMATO_API_KEY` (set only one).

```sh
node <this-skill>/scripts/page.mjs list
node <this-skill>/scripts/page.mjs get <id>
node <this-skill>/scripts/page.mjs skills '<id or draft>'
node <this-skill>/scripts/page.mjs models
node <this-skill>/scripts/page.mjs execution-users [keyword]
```

See [pages](references/pages.md) for read commands and page addresses, [forms](references/forms.md) for form fields, validation, and direct write commands, and [tasks](references/tasks.md) for typical procedures.

## Choose the operation

- For an explicit request to create or change an agent, use the [direct write commands](references/forms.md#direct-writes) as the current caller. No page or additional request to save is needed. A request for advice alone leaves the definition unchanged.
- For live edits, a draft to review or an existing unsaved change, use the [live form](references/forms.md#live-page-targets-and-operations-inside-the-platform) with `ontoplato-page-operator`. Initiate a requested save and let the platform handle confirmation. Never overwrite a draft or bypass pending confirmation with another request.
- Consult the relevant catalog when choosing a model or skills. When the user specifies no model, follow the domain default on creation and keep the current selection on edits. Write names, descriptions, conversation starters and prompts in the user’s language.
- Creation and editing require save permission. Editing also requires edit access to the target. See `ontoplato-permission`. Report refusals and incomplete work without escalating privileges.

## Distinguish audience, data scope and tools

- **Audience**. A new agent defaults to Only me. Keep this default unless sharing is requested. Enabling the agent does not open it to the whole domain.
- **Data scope**. `classNames: []` adds no class restriction. The caller’s existing permissions still apply. Never report this as blocking all data access.
- **Tools**. Instructions describe the task and the skill selection determines which skills are loaded. Neither enforces access control.

### Protected skills and execution identity rules

- **Protected skills**: some skills (such as `selectionScope: "system-only"`) are hidden from callers who may not view them; the page, `get`, and catalogs show only skills visible to the current caller. If an agent holds an invisible skill, any update that includes `skills` is refused as a whole (other fields in that request are not written either, and the refusal does not name the skill). Omit `skills` unless the user explicitly asks to change skills; if an explicit skills change is refused, report that someone who can see the complete selection must make the change — never send back the subset returned by `get` as a workaround.
- **Default automation identity (`executionUserId`)**: only a domain governance administrator may add, remove, or replace this field (check `canSetExecutionUser` from `execution-users`). Other editors who try to change it are rejected with 403, while omitting it or keeping the stored value succeeds; new forms default to `null`. If the configured user is later disabled, deleted, or removed from the domain, automated runs fail explicitly rather than falling back to the reader.

## Identify the target and report the result

Use the [page context or list](references/pages.md) to identify the target. Delete only on an explicit request with a known target. Report just the requested result and unfinished work, without internal IDs or field names unless requested. Distinguish a saved definition from verified agent behavior.
