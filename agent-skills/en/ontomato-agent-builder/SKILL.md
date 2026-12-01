---
name: ontomato-agent-builder
description: "Create and edit agent definitions on the ontology manager's product-layer agent settings page (prompt, model, skills, classes, external MCP services and default automation identity): write directly outside the platform, or use live page tools inside it."
compatibility: Targets Ontomato 5.0 and requires Node.js 18 or newer; the suite version and supported range are set at formal delivery.
---

# Ontomato agent settings

The ontology manager's product-layer agent settings page: `/ontology/agents` lists agents, `/ontology/agents/<id>` is one and `/ontology/agents/new` starts a new one. Use the bundled `scripts/page.mjs`; the commands, form format and typical procedures are in [pages](references/pages.md), [forms](references/forms.md) and [tasks](references/tasks.md). The script and format documents come from the public repository unchanged.

`executionUserId` defaults to `null` and applies only to automated/unattended runs (such as scheduled tasks or automated workflow steps); interactive runs with a logged-in user always inherit that user's permissions. Only a domain governance administrator may change it: other editors keep the stored value, and any request that adds, removes or replaces it is rejected with 403. If the configured user is disabled, deleted or removed from the domain, unattended runs fail explicitly. `execution-users` lists the selectable users; when `canSetExecutionUser` is false, say that it cannot be set.

Outside the platform set `ONTOMATO_URL` and use `ONTOMATO_API_KEY` or `ONTOMATO_TK`; without `ONTOMATO_SKILL_SCENARIO=platform` the `create`, `update` and `delete` commands call the definition endpoints directly. Inside the platform the runtime supplies the addresses and credential: open the agent settings page with `present`, fill fields with `fill_form`, and save via `page_action` (or let the user save on the page). Never ask the user to paste a key into the conversation or a command.

The packaged `COMPATIBILITY.md`, linked under the title, records the supported range. Explain results to the user in their language.
