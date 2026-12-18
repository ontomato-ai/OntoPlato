---
name: ontoplato-agent-builder
description: Use when the user wants an assistant dedicated to a kind of business work, or wants to change an existing assistant's wording, conversation starters, skills, model, execution engine, data scope, connected external tools (MCP), or automation identity; creates or updates OntoPlato agents from the business goal. Use ontoplato-engine-adapter-builder to develop a new execution engine adapter and ontoplato-permission for member and role permissions.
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
- Creation and editing require save permission. Editing also requires edit access to the target. On refusal, follow [When it cannot be done](#when-it-cannot-be-done) without escalating privileges.
- When the data the agent needs is not modeled yet, hand off to `ontoplato-model-builder`; for missing metrics or actions, `ontoplato-capability-builder`; for an execution engine the platform does not support yet, `ontoplato-engine-adapter-builder`.

## Distinguish audience, data scope and tools

- **Audience**. A new agent defaults to Only me. Keep this default unless sharing is requested. Enabling the agent does not open it to the whole domain.
- **Data scope**. `classNames: []` adds no class restriction. The caller’s existing permissions still apply. Never report this as blocking all data access.
- **Tools**. Instructions describe the task and the skill selection determines which skills are loaded. Neither enforces access control.

### Protected skills and execution identity rules

- **Protected skills**: some skills (such as `selectionScope: "system-only"`) are hidden from callers who may not view them; the page, `get`, and catalogs show only skills visible to the current caller. If an agent holds an invisible skill, any update that includes `skills` is refused as a whole (other fields in that request are not written either, and the refusal does not name the skill). Omit `skills` unless the user explicitly asks to change skills; if an explicit skills change is refused, report that someone who can see the complete selection must make the change — never send back the subset returned by `get` as a workaround.
- **Default automation identity (`executionUserId`)**: only a domain governance administrator may add, remove, or replace this field (check `canSetExecutionUser` from `execution-users`). Other editors who try to change it are rejected with 403, while omitting it or keeping the stored value succeeds; new forms default to `null`. If the configured user is later disabled, deleted, or removed from the domain, automated runs fail explicitly rather than falling back to the reader.

- **System agents**: built-in system agents cannot be deleted or disabled, and their prompt and built-in skills are managed by the platform; you can only add skills or change other editable settings. Changing those items is refused with `SYSTEM_AGENT_FIELD_LOCKED`, a fixed platform rule rather than a permission gap or defect; explain it, then adjust the editable settings or create a custom agent for a different responsibility.

## When it cannot be done

- **Permission refused (403)**: state the completed steps and where it stopped. For a missing management operation such as saving agents (`MANAGEMENT_FORBIDDEN`), ask the domain administrator; for missing edit access to the target agent (`OBJECT_FORBIDDEN` for edit, or `PRIVATE_DRAFT`), ask its author or a co-author to add the user as a co-author; only a domain governance administrator can change the automation identity. Name the specific missing permission from the response, never guess, and never reveal skill, member, or data names hidden by the missing access. See "Read a refusal and point to the right person" in `ontoplato-permission`.
- Correct parameter or field validation errors as indicated and save again; when a needed capability is confirmed missing from the platform, offer feedback through `ontoplato-feedback`.

## Identify the target and report the result

Use the [page context or list](references/pages.md) to identify the target. Delete only on an explicit request with a known target. In business language, report which assistant was created or changed, who can use it, what it can do, where to open it, and what remains unfinished, omitting internal IDs and field names (such as `classNames`, `executionUserId`, or `selectionScope`) unless requested. Distinguish a saved definition from verified agent behavior.
