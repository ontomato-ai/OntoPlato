# Migrating an Existing Page into the Product Layer

Follow this step-by-step guide when moving an existing page (such as a legacy business page, frontend prototype, or standalone Vue page) into the OntoPlato product layer as a standard panel application.

There is one core goal: **preserve everything humans can see and do while giving agents the exact same form, button, API, and permissions.**

---

## 1. Role of the original page

The original page is your **specification**, not source code to copy-paste.

Before writing code, turn the original page into two checklists to verify against after migration:

1. **Visible business content checklist**: every block of business data shown to users (table columns, summary numbers, detail cards/fields, charts, and role-based visibility).
2. **Executable actions checklist**: every user action (filtering, switching tabs, navigating to details, creating, editing/saving, deleting, approving, batch actions, and confirmation requirements).

> Migrate only what the original page actually uses today — neither pre-build speculative future features nor drop key existing operations.

---

## 2. What migrates and what must not be copied verbatim

Only two kinds of content move over directly. Layout structure (two-pane cards, toolbars, header placement, dialog
shells) is rebuilt with standard HTML, flex/grid, `@container` and platform tokens (`--sdk-*`, `--spacing-*`,
`--page-gutter`, `--page-content-gap`). Static copy, section headings, help notes and pure visual polish stay in
`panel.html` (localized strings in `panel.json` `content.messages`) without a projection.

Direct business API calls, frontend sums, counts or business judgments, hand-coded tables, cards or forms reading raw
record fields, and third-party UI libraries (`el-*`, `--el-*`, `v-loading`, `element-plus`) must not be copied. Rewrite
each one by [standard](standard.md) 3.1: reads and writes go through projections and declared operations, business
calculations belong to the capability layer, official base components (`ObjectList`, `ObjectSummary`, `ObjectForm`,
`ObjectHeader`, `ObjectRefCard`, `MetricCard`, `RecordTemplate`, `RecordGraph`, etc.) present the data, and data-free
primitives become `<page-header>`, `<sdk-*>`, `v-sdk-*`, `--sdk-*`.

---

## 3. Map each checklist item to the product and capability layers

Run `node <this-skill>/scripts/ontomato.mjs panel type <type-id>` to inspect existing platform and ontology reads and operations:

| Original page element | Where it belongs in the product layer |
| --- | --- |
| **Lists, details, forms (customer classes such as `Student`, `Order`)** | Bind projections to platform generic reads (`query`, `record`, `form`, `createForm`). `bindsElement` in the catalogue marks applicable types only; every actual binding must go through a declared read or operation. |
| **Platform objects (such as `platform:Relationship`, `platform:Application`)** | Bind projections to built-in platform reads and management operations. |
| **Business-defined counts, summary sentences, status judgments** | Author a `MetricView` (read; the platform derives its source object types from the code explanation and refreshes after writes) or `Action` (write). Base components format only as standard 3.1 rule 4 allows: `RecordTemplate` fixed sentences, exact-match `valueMap`, or local text matching (`filteredCount`) on a complete unpaged list; paged lists always use the owner's `total`. |
| **Edit/save, delete, approve, create, global batch actions** | Bind published `Action`s or built-in platform operations. Edit Actions must accept every attribute people should edit (same name, `{ "formField": "/pointer" }`, or `{ "formFields": { "k": "/pointer" } }`; unaccepted attributes become read-only). Create and global actions use targetless Actions (`target: { source: "none" }`, listed under `targetlessOperations` in `panel type <type-id>` or by `panel type --all`). See [customer ObjectType forms & Actions](panel-authoring/recipes/customer-object-forms-and-actions.md). |
| **Missing business capability** | Have the capability owner add the read, MetricView, form field, or Action; never work around it in panel scripts. |

Read sections 1, 3, and 4 of [customer ObjectType forms & Actions](panel-authoring/recipes/customer-object-forms-and-actions.md) for the current boundaries of customer-class forms and targetless Actions before designing the migration.

---

## 4. State placement: public state, `deepLink`, and private Vue state

Follow the [public state and `deepLink` rules](panel-authoring/recipes/url-parameters.md#public-state-and-deeplink-rules-authoritative-rule) to decide what belongs in `manifest.state`, what may set `deepLink: true`, and what stays in private Vue state.

> Read projection-provided signals (selected label, list `total` / `loadedCount` / `filteredCount`, form `dirty`, owner scalar outputs) via `usePanelOutput(member, name)` instead of writable public state. Presence, equality, or zero checks for `v-if` visibility are not business calculations.

---

## 5. Component selection and visual overrides

Follow the [component and asset reuse order](panel-authoring/recipes/component-vs-panel-responsibility.md#component-and-asset-reuse-order-authoritative-rule) (official defaults → panel CSS/theme tokens → `config` → official Vue slots → custom domain component as last resort); see [Controls & guardrails](panel-authoring/recipes/controls-and-guardrails.md#override-official-component-appearance-with-panel-css) for concrete CSS override examples.

---

## 6. Button classification

Apply [standard](standard.md) 3.1 rule 2 in three kinds:

1. **Pure page interaction buttons**: plain `<sdk-button>`, no projection.
2. **Buttons that start a business write**: an `OperationButton` projection, `ObjectList` `config.rowActions`, or `ObjectHeader` `operations`.
3. **Form Save / Discard**: `ObjectForm`'s own bar (`config.actions: "footer" | "create-only"`), or `<page-header :draft="formDraft">` wired with `usePanelFormDraft("form")`. When another member's operation submits a form draft, write `"operationDrafts": { "<operation>": { "slot": "<form member>" } }` at that member's placement.

---

## 7. Application entries, admission, and frame

- **Entries (`application.json`)**: the app ID starts with `app-`, and entry paths sit under `/applications/<app-id>/`. Every entry has `names`; a detail entry kept out of the menu sets `inMenu: false` and declares `detailOf` pointing to its owning list entry in the same application. Write entry fields, menu and admission by [Application source](../GUIDE.md#application-source); the first publish's `initialOpenEntryIds` lists only grantable (non-detail) entries. Build cross-entry URLs with `panelAddress(DETAIL_PATH, { selected: ref.primaryKey })` from `@ontomato/sdk/panel`.
- **Frame panel**: omit for the platform's default app menu; author a custom frame only when entries share frame-level state (deep-linkable frame state appears as `frame.<name>` in URLs). Frames are omitted beside conversations.

---

## 8. Verification checklist

1. **Static check**: `node <this-skill>/scripts/ontomato.mjs panel check <app-dir>` passes cleanly.
2. **Preview & publish**: preview and publish as in [Check, preview, and publish](../GUIDE.md#check-preview-and-publish), then open the published entry.
3. **Original checklists**: verify every visible block and action under real data and permission denials.
4. **Dual-width check**: inspect at both full-page and beside-conversation narrow widths (no overflow, clean stacking, scrollable dialogs).
5. **Live assistant check beside a conversation**: have the assistant read the current page state, move to another record or entry, switch a tab or filter or open the create dialog, fill a form with `fill_form` without saving, and request a save or delete through `page_action`; check each result matches what a person gets on the page.

---

## 9. Common pitfalls

Mistakes already listed in the standard 3.1 examples are not repeated here. When migrating, also watch for:

| Pitfall | Why it fails | Correct approach |
| --- | --- | --- |
| Passing whole row records into cell slots or doing math in slots | Breaks row data boundaries | `ObjectList` slots receive `value` / `displayText` / `tone` only; use nested `<projection :inputs="{ target: ref }">` for row details (see [list slots and row operations](panel-authoring/recipes/list-slots-and-row-operations.md)) |
| Expecting clickable row selection without a writable public `selected` state (or with a fixed literal) | Lists forbid private selection | Declare `outputs.selected` (object type) on the list projection and wire it to a writable public state at the placement: `outputs: { selected: { state: "selected" } }`; or navigate on `@choose` |

---

## 10. Example: Student Directory & Maintenance

The original is a legacy Vue page: a student directory, a pending-review count, detail editing, a create dialog and
delete. It calls business APIs directly, counts pending students and builds the sentence in the frontend, hand-codes an
`el-table` that marks `pendingDays > 3` red, keeps the create dialog and status filter in private Vue state, and saves by
posting to the API.

Start from the [list-detail-edit template](templates/list-detail-edit/README.md). Keep the selected student, search term
and edit mode in public state; the address restores only the selection and search term. Bind list and detail reads to the
Student class and bind create and save to its named Actions. A missing or forbidden student shows the reason in place in
the detail header; switching students or opening create confirms unsaved edits first.

Show the pending count through an owner-defined MetricView projection. If the page needs delete, bind the domain's
delete Action and the selected student with `OperationButton` (see [invoke owner operations](panel-authoring/recipes/invoke-owner-operations.md)).
After a successful write, the platform rereads the affected lists and metrics from the operation's declared effects.
