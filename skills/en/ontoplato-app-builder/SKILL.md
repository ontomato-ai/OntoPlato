---
name: ontoplato-app-builder
description: Create, change, troubleshoot, preview, or publish an OntoPlato application from business requirements, including its pages, operations, and access rules.
compatibility: Requires Node.js 24+. Inside the platform, URLs, credentials, and the mounted workspace are provided automatically; outside the platform, set ONTOMATO_URL and ONTOMATO_TK or ONTOMATO_API_KEY (or configure application.yml).
---

# OntoPlato App Builder

## Talk about how people will use the application

Users know their business and need no background in ontology modeling or programming. Use their words to describe who can do what and what they will see. Choose the implementation yourself. In every turn, include only what helps them decide, follow progress, use the result, or check it.

- Check existing rules first. Ask only when an unresolved choice changes the business outcome. Make the difference concrete. For example, “If an expense is submitted in March and approved in April, should Finance count it in March or April?”
- Describe progress in terms of what has changed for users. If blocked, explain which step is affected and what happens next.
- In business discussions use names from the user or the screen. Omit field keys, internal IDs, file paths, commit hashes, and tool output. When a platform concept matters, explain its practical effect before naming it. If the user explicitly asks for technical details, give the specifics they asked for.

## Start with the user's task

Identify whether this is a new build, a change or an investigation. Inspect the target workspace and application. Reuse suitable entries, objects, Actions, workflows and roles. Proceed when the target is clear. Edit only affected parts of an existing application. A wording change needs no model or access changes.

Distinguish visibility, registration and suitability for reuse. Query catalogs cover only what the current caller can read. If a workflow references an object missing from a query, follow the reference and explain what remains unverified. Do not infer absence across the domain, create a duplicate or expand access.

## How an application is structured and split across layers

This skill coordinates the layer skills and directly handles the application definition (`application.json`), entries and admission, static assets, preview, commits, and publishing. **Application IDs must begin with `app-`, and application and entry paths must live under `/applications/<app-id>/`.**

Applications get rewritten repeatedly, so anything that must survive a rewrite—business data, calculation rules, operational steps, and who may do what—does not live in the application. It belongs to its single owner across four layers and executes in one place on the platform. Dependencies are one-way (product → capability → fact, with governance constraining the first three); decompose top-down from what people need to get done, build bottom-up from the lowest missing layer, and never work around a missing lower layer inside a panel:

| Layer | Question it answers | What belongs here |
| --- | --- | --- |
| Fact | What exists and what state is it in? | Business classes, attributes, relationships, and records; people, departments, and positions come from platform organization |
| Capability | How is it calculated, changed, or carried out? | MetricViews, Actions, Workflows, Triggers, Functions, and business knowledge |
| Governance | Who may use which capability and touch which data? | Roles, Action and MetricView grants, row/column data permissions, and workflow step grants |
| Product | How is it shown and interacted with? | Base components, projections, panels, applications, and agents |

Three boundaries: **fact vs. capability** separates data from logic; **capability vs. governance** asks whether a rule restricts who may see or act ("my tickets" is a query input → capability; "only this workshop's tickets" is an access boundary → governance); **capability vs. product** asks whether a number or rule must agree everywhere and withstand audit (yes → capability; display preference only → product). Accounts, applications, entries, and platform definitions are platform objects (`platform:*`) accessed through built-in platform reads and management operations.

**Permissions break into three questions—settle who may enter before publishing:**

1. **May this user enter this entry?** (decided by the platform application catalog via entry grants): Authors and co-authors can always enter every entry of their own application; the open list only governs everyone else. For everyone else, being in the menu or being a domain administrator does not grant entry; on first publish only entries listed in `initialOpenEntryIds` open to the domain (include non-menu detail pages too), and entries added later are granted via permission policies.
2. **May this user use this content?** (decided by usage grants): A newly published MetricView defaults to author-only; panels and projections each have their own usage grants.
3. **Which data may they read and which operation may they run?** (decided by the owner on every request for the caller's identity): Action execute permission must be granted to the roles using the page (otherwise the panel type table omits it); hiding a button never revokes permission.

## Which atomic skill to use for each layer

Every layer has a single owning skill. This skill delegates to them without repeating their rules or commands:

| Layer and task | Owning skill |
| --- | --- |
| Fact layer: ontology modeling, data mapping, relationship storage, and test data | `ontoplato-model-builder` |
| Querying: inspect class schemas, distinct values, and run ontology DSL queries | `ontoplato-query` |
| Capability layer: author, trial, and publish Actions, MetricViews, and Functions | `ontoplato-capability-builder` |
| Capability layer (workflows): orchestrate and publish multi-step Workflows, Cases, Praxis ledgers, and Triggers | `ontoplato-workflow-admin` |
| Governance layer: configure organization, roles, and entry, object, interface, and row/column data permissions | `ontoplato-permission` |
| Product layer (UI): SDK component selection, custom domain components, projections, panels, `panel scaffold`, and `panel check` | `ontoplato-panel-builder` |
| Product layer (agents): define agents and capability bindings | `ontoplato-agent-builder` |
| Data analysis delegation and operating published pages | `ontoplato-analyst` · `ontoplato-page-operator` |

## Preview, committing, and publishing

When writing `application.json`, follow [Application source](GUIDE.md#application-source). Handle changes in the current platform conversation in this order.

- **When to commit**: commit once a complete change passes `ontoplato-panel-builder`'s `panel check` and any other relevant checks.
- **How to commit**: call `commit_files` with only the files you added, changed, or deleted and a clear message.
- **Show the preview**. In the current builder conversation, use `present({target:"/app-builder",state:{pane:"side",tab:"preview"}})` to open the pane without changing the application or session. Selecting the tab alone leaves a closed pane hidden. Use `observe_display` and its `previewPage` to check the mounted candidate entry when needed.
- **Commit and settle entry access before publishing**: publishing includes only committed content; before first publish, configure `initialOpenEntryIds` and required capability grants per the three permission questions above and [Application source layout](GUIDE.md#application-source).

For a preview, show the candidate without activating live workflows, granting real members access or writing business data. An explicit request to publish authorizes initiating publication once. Let the platform handle confirmation. Use Application Builder's Publish operation inside the platform and `panel register <app-dir>` outside. See [Preview and publishing](GUIDE.md#preview-and-publishing).

Report only verified results relevant to this request. For a simple action such as opening a page or changing a label, one sentence with the result and any essential limitation is enough. When handing over a complete application, explain where to look, what works, and what remains simulated or disconnected. Distinguish draft, preview, and publication. Opening a preview does not establish that its controls work. Report missing grants from the publication receipt and distinguish publication, role access, and verified use by a member.

## Common commands and references

Run application-layer commands via `node <this-skill>/scripts/ontomato.mjs` (see [GUIDE.md](GUIDE.md#connection-and-workspace) for connection setup):

```text
sdk icons                                    # List application icons available in the current SDK
panel applications                           # List navigable applications for the current user
panel uses <applicationId>                   # List entries of an application the caller may enter
panel register <dir|json|@file>              # Publish an app directory externally or register legacy single-panel material
panel delete application <id>                # Delete a draft/trial application through its owner
workspace <list|create|get|tree|commits|...> # Manage personal workspaces and commits outside the platform
agent <...>                                  # Delegate to an agent inside the platform
```

| What you want to do | Where to look |
| --- | --- |
| Connection setup, `application.json`, entry admission, static assets, workspaces, and preview write protection | [Technical guide](GUIDE.md) |
| Decompose an existing application across the four layers (with template and example) | [Decompose an app by the OntoPlato standard](references/app-standard/guide.md) |
| Check and publish an app externally, or handle legacy single-panel registration materials | [Check, preview, and publish](references/register-and-open.md) |
| Pick SDK components, write projections/panels/custom components, UI design, templates, and `panel check` | `ontoplato-panel-builder` |
