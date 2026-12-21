---
name: ontoplato-panel-builder
description: "Build or adjust business pages and UI components: lists, details, create and edit forms, operation buttons, metric charts and board cards, relationship graphs, conversation entries, and more. Reuse existing components first, write or package custom components when needed, and validate the page before delivery. Use ontoplato-app-builder for whole-application entries, who can enter, preview, and publishing, and ontoplato-model-builder or ontoplato-capability-builder for the data model, metrics, and actions behind a page."
compatibility: Requires Node.js 24+. Inside the platform, URLs and credentials are provided automatically; outside the platform, set ONTOMATO_URL and ONTOMATO_TK or ONTOMATO_API_KEY (or configure application.yml).
---

# OntoPlato Panel Builder

This skill owns **product-layer UI authoring and validation**: selecting SDK base components, registering custom domain components, writing projections (`projections/*.json`) and panels (`panels/<id>/*`), scaffolding management pages, and running `panel check`. Application layer decomposition, `application.json`, entry admission, preview, and publishing belong to `ontoplato-app-builder`; ontology modeling, querying, Actions/MetricViews/Functions, workflows, and permissions belong to `ontoplato-model-builder`, `ontoplato-query`, `ontoplato-capability-builder`, `ontoplato-workflow-admin`, and `ontoplato-permission`.

## Design around the main task

Start with what the user needs to do. Look for reusable panels and projections. A list helps locate a record, a detail view explains it, and a form collects changes. Keep existing data and operations for layout or wording edits. For a new page, select components and look up their data, configuration and events in the current SDK. See the [application design guide](references/application-design.md) for layout work.

Start with [Panel and projection source files](GUIDE.md#panel-and-projection-source-files). Place styles and interaction code in the panel’s `panel.css` and `panel.mjs`. Use `sdk read` for the current component documentation. The browser paths in `sdk current` are not workspace directories. Run `panel check <application-root>` and address the reported issues without inspecting the checker source.

## Common commands

Run commands via `node <this-skill>/scripts/ontomato.mjs` (see [GUIDE.md](GUIDE.md#connection) for connection setup):

```text
sdk current                                                                # Inspect the current SDK release
sdk read docs/components.md                                                # Grouped overview: one line per panel component
sdk read docs/components/<Name>.md                                         # Full data, config, slots, and events for one component
panel type <id> [--read <name>]                                            # Inspect object-type reads, parameters, resultSchema, and operations
panel projections [--component <id>] [--object-type <typeId>] [--q <text>] # Find reusable projections
panel scaffold <type> <new-dir>                                            # Generate catalog + detail page scaffold
panel check <dir>                                                          # Validate source, declarations, styles, and bindings online/offline
component list [--search <text>] [--offset <n>] [--limit <n>]              # Query the unified component catalogue (all 4 sources, full componentId & ports)
component read <id> | register <dir> [--revision <n>]                      # Read or register individual domain components
```

Always pick components from `component list` (or the SDK docs) and **copy the returned full `componentId` verbatim** (for example `@ontomato/sdk:ObjectList`, `charts:Pie`, `domain-package:charts:Pie`, or `domain-component:<uuid>`)—never hand-write source prefixes, domain IDs, versions, or digests. There is no `sdk list` and no top-level `read ObjectType`. For data-free `<sdk-*>` primitives and `--sdk-*` theme tokens, run `sdk read docs/components/ui-primitives.md` and `sdk read docs/components/theme-tokens.md`; `sdk read docs/reference.md` is the full API manual on demand.

## What you want to do → where to look

Pick the row for your task and read only the references or component pages you need:

| What you want to do | Where to look |
| --- | --- |
| Browse available panel components by purpose | `sdk read docs/components.md` (then `sdk read docs/components/<Name>.md`) |
| Find reusable projections by component or object type | `panel projections [--component <componentId>] [--object-type <typeId>] [--q <text>]` (filters before paginating) |
| Choose a starter page layout (catalog+detail, split edit, modal edit, app frame) | [Page templates](references/templates/README.md) · [Panel authoring guide](references/panel-authoring/guide.md) |
| Move an existing page into the product layer | [Migrating an existing page into the product layer](references/migrate-existing-page.md) (for app decomposition see `ontoplato-app-builder`) |
| Design and polish workspaces and platform visual language | [Application design guide](references/application-design.md) |
| Plan page layout, `<page-header>`, split panes, button placement, and container responsiveness | [Layout and page header](references/panel-authoring/recipes/layout-and-page-header.md) · `sdk read docs/components/PageHeader.md` · `TwoPaneLayout.md` |
| Use `<sdk-*>` dialogs/drawers, notices, theme tokens, and CSS overrides | [Controls and guardrails](references/panel-authoring/recipes/controls-and-guardrails.md) · `sdk read docs/components/ui-primitives.md` · `sdk read docs/components/theme-tokens.md` |
| Cross-entry navigation, flat URL parameters, and `deepLink` rules | [Flat URL parameters and deepLink](references/panel-authoring/recipes/url-parameters.md) |
| Decide between default component, CSS override, `config`, slot, or custom component | [Component vs. panel responsibility and reuse order](references/panel-authoring/recipes/component-vs-panel-responsibility.md) |
| Read projection read-only outputs (`usePanelOutput`) or wire across members | [Projection outputs](references/panel-authoring/recipes/projection-outputs.md) |
| Display lists, tables, card grids, tabs, or grouped draggable grids | `sdk read docs/components/ObjectList.md` · `sdk read docs/components/GroupedGrid.md` |
| Filter/sort lists, or bind read parameters and component events | [Bind read parameters and events](references/panel-authoring/recipes/bind-read-parameters-and-events.md) · `sdk read docs/components/ObjectList.md` |
| Custom table column slots, expandable row details, or row operations | [List slots and row operations](references/panel-authoring/recipes/list-slots-and-row-operations.md) · `sdk read docs/components/ObjectList.md` |
| Render object headers, summaries, typed values, banners, or reference cards | `sdk read docs/components/ObjectHeader.md` · `ObjectSummary.md` · `TypedValue.md` · `RecordTemplate.md` · `InfoBanner.md` · `ObjectRefCard.md` |
| Build create/edit forms with dirty/discard guards (`ObjectForm`, `usePanelFormDraft`) | [Save a form](references/panel-authoring/recipes/save-a-form.md) · `sdk read docs/components/ObjectForm.md` |
| Bind create/edit Actions for customer object classes (including targetless Actions) | [Customer object forms and actions](references/panel-authoring/recipes/customer-object-forms-and-actions.md) · `sdk read docs/components/ObjectForm.md` |
| Trigger owner operation buttons, batch actions, or file uploads | [Invoke owner operations](references/panel-authoring/recipes/invoke-owner-operations.md) · `sdk read docs/components/OperationButton.md` · `FileUploadControl.md` |
| Embed metric charts, KPI cards, counts, or single-member refresh | [Offline check and SDK docs](references/panel-authoring/recipes/offline-check-and-sdk-docs.md) · `sdk read docs/components/MetricChart.md` · `MetricCard.md` · `ObjectCount.md` |
| Display ontology/custom graphs linked with one-hop relations | [Graph and relations](references/panel-authoring/recipes/graph-and-relations.md) · `sdk read docs/components/InstanceGraph.md` · `RecordGraph.md` · `ObjectRelations.md` |
| Pick child records or browse file trees, text, and annotated code | [Child records](references/panel-authoring/recipes/child-records.md) · `sdk read docs/components/ObjectTree.md` · `ObjectTextReader.md` · `AnnotatedCode.md` |
| Place official `AgentChat` or conversation entries and style/slot them | [Conversation entries](references/panel-authoring/recipes/conversation-entries.md) · `sdk read docs/components/ConversationEntry.md` · `sdk read docs/components/AgentChat.md` |
| Offer PDF download, Pin to board, or custom artifact follow-ups in conversation result previews | Declare `downloadReportPdf` for `sessionTarget` and a targetless `pinToBoard` (`personalBoards.pin`) on `AgentArtifactPreview`, or call `component.requestArtifactAction(message)` on the chat projection ref; omit `#artifact-actions` to keep host defaults · [Report preview and follow-ups](references/panel-authoring/recipes/conversation-workbench.md#conversation-result-actions) |
| Change the personal board the user chose **Edit with an agent** on (`/home?board=<panelId>`) | Read the board source file the host attached to that message (ordinary messages carry none), edit it, run `panel check`, and write a `.board.json` candidate for the user to review and confirm; never read or save the board directly · [Edit a personal board](references/panel-authoring/recipes/personal-board-editing.md) |
| Build a conversation workbench with agent/task navigation, `AgentPicker`, and artifact preview | [Conversation workbench](references/panel-authoring/recipes/conversation-workbench.md) · `sdk read docs/components/AgentArtifactPreview.md` |
| Handle narrow containers, availability gating, and compact slot projections | [Availability and narrow containers](references/panel-authoring/recipes/availability-and-narrow-containers.md) |
| Run `panel check` offline against a local SDK release directory | [Offline check and SDK docs](references/panel-authoring/recipes/offline-check-and-sdk-docs.md) |
| Understand the page context agents see and verify page-assistant operability | [Assistant context](references/panel-authoring/recipes/assistant-context.md) · [Runtime contract](references/panel-authoring/RUNTIME.md) |
| Inspect panel/projection file contracts, custom components, management recipes, and the product standard | [Technical guide](GUIDE.md) · [Management pages](references/management-pages.md) · [Product-layer standard](references/standard.md) |
| Migrate built-in platform management panels | [Platform development](references/platform-development.md) |

## Put it in the market

To share components with other domains or deployments, they must be made into a component package; a separately registered domain component (`domain-component:<uuid>`) cannot go to the market. Follow the documentation page *Make and submit market packages* for packing, validation, and submission: when `ontoplato-product-guide` is installed alongside this skill (the in-platform App builder agent always carries it), read `<this-skill>/../ontoplato-product-guide/references/docs/capabilities/market-packages.md`; otherwise read `docs/en/capabilities/market-packages.md` in the OntoPlato source at the target version. This section covers only the decisions specific to component packages:

- **Check offline first**: before handing the package to `market-cli`, check it with `panel check --component-package <dir>` (platform-shared) or `--domain-component-package <dir>` (domain).
- **Align versions**: `version` in the component package's `package.json` must equal the market version; raise both together after a change, and never overwrite a published version.
- **`provides`**: list only component IDs declared in the package that you want to offer; component packages cannot declare inputs.
- **The installer chooses where it goes**: the same package can be installed as a platform-shared package (by a super admin in **Super Admin Console → Market**) or a domain component package (**Application gallery → Market**), and the component ID prefix in panels differs accordingly; keep copying IDs verbatim from `component list`.
- **Completion evidence**: `market-cli stage` exits with 0 and lists the package; after **Install from file** with the generated package on a test instance, `component list` finds the package's components. When submitting to a source, deliver the pull request link and state that the market catalog will not show the package until it is merged and published.

## Explaining Results and Blockers

Tell the user what the page shows, which operations it offers, which business objects or metrics its data comes from, where the change is saved, and that others can use it only after application preview and publishing. Leave out projections, `panelUses`, `componentId`, `panel.json`, `resultSchema`, `governed_product_object`, and internal IDs unless the user explicitly asks for technical details.

When something cannot be done, first report what is finished, then classify the failure by command output, `panel check` errors, or the HTTP status, `code`, `message`, and `params` an API returns. Do not guess, and do not pass along `detail`, HTML, or stack traces:

- **Needed data or operation missing from the type table**: Do not hand-write the binding; first read the notices the type table returns. `customerTypesUnavailable` (printed as "Customer type catalogue is unavailable") means reading the domain's business object catalogue failed authentication (401) or authorization (403); do not report it as a missing business model. Use the returned `reason` to distinguish expired or invalid credentials (ask the user to sign in again or check credentials) from a permission refusal (follow the next item); if `reason` does not specify the cause, report that the business object catalogue is currently unreadable without guessing. When an action is missing or `panel check` reports `not declared in the type table`, check `unavailableActions` (printed as "Action … is unavailable") first: an action listed there has a missing function or an invalid definition, so hand off to `ontoplato-capability-builder` to fix and republish it. If it is not listed there, confirm with `ontoplato-capability-builder` that the action is published; only a published action that is still not listed means the current identity lacks execution rights (`panel type` lists only actions the current identity can execute), so ask the domain administrator to grant them to the roles that use the page (`ontoplato-permission`). If the catalogue is readable, no such notice appears, and the needed business object or read is still absent, it is a model or metric gap; hand off to `ontoplato-model-builder` or `ontoplato-capability-builder`.
- **Insufficient permission (403)**: Name the missing permission from the structured 403 and follow "Read a refusal and point to the right person" in `ontoplato-permission` to tell whether to ask the object's author or the domain administrator.
- **No existing component produces the desired result**: Try official components, installed component packages, style overrides, `config`, and slots in turn, then register a custom domain component. These are existing extension paths, not platform gaps. Only after the SDK component catalog and `ontoplato-product-guide` confirm a platform change is needed, use `ontoplato-feedback` to draft feedback from this conversation and submit it after the user confirms.
- A 5xx, timeout, expired credential, or bad argument means only that this attempt failed; fix it and retry, and do not call it a platform limitation.

## Check the result

Read through declared projections and write through registered operations. Opening a page must not write business data. Keep business calculations in the capability layer and access decisions on the server, independent of button visibility. See the [product-layer standard](references/standard.md) for rules and examples.

Run `panel check` on the target directory for structural, import and binding errors. Fix the locations it reports. In preview, follow the user’s entry to the main operation and check the target, feedback and available width. Identify any behavior that still requires a live write without triggering it in preview.
