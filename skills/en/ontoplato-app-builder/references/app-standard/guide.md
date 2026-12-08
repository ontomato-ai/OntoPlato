# Decompose an Application by the OntoPlato Standard

This guide helps you decompose an existing application according to the OntoPlato product-layer standard: what belongs in UI components, where data comes from, how content is grouped into panels, how entries and permissions are defined, and which business rules do not belong in the UI. The output is a checklist ready to assemble on the platform.

After decomposition, follow the [App Builder Technical Guide](../../GUIDE.md) to author panels with the current SDK, check, preview, and publish the application. Verify directly usable capabilities against the released component catalogue and owner declarations.

## Read first

Read the [Product Layer and Application Composition Standard](../standard.md) first. If you already have an existing page (such as a legacy page or prototype) to move into the product layer, read [Migrating an existing page into the product layer](../migrate-existing-page.md) alongside this guide.

## Steps

### 1. List pages and entries to migrate

Record four items per page: path, menu label, who can enter, and what actions are available on the page. List everything before decomposing.

### 2. Decompose page by page

Use the [decomposition checklist](references/decomposition.md) to produce one sheet per page, assigning every block to one of five buckets:

| On the page | Belongs to |
| --- | --- |
| How it draws and interacts (list, form, chart, button, tree) | Base component |
| A base component bound to ontology elements (which data, which operation, or which agent) | Projection |
| How blocks are laid out, what is selected, and how members coordinate | Panel |
| Path, menu label, and entry admission | Application entry |
| How values are calculated, mutated, and authorized | Capability layer (MetricViews, Functions, Actions) — never in the UI |

Key rules:

- **Decide by ontology binding, not future reuse.** Anything bound to ontology data is a projection, even if used only once.
- **Decompose completely.** What the page assistant can observe and operate equals what is decomposed into projections; anything hidden in private page code is invisible to the assistant.
- **Leave no business rules in the UI.** List calculations, validations, state transitions, and permission checks under the capability layer; for business-defined summary sentences ("12 total, 3 pending"), owners provide the numbers and `RecordTemplate` fills the fixed template without calculating new values.
- **Turn reusable composed blocks into panels** so other panels can nest them cleanly instead of reassembling them.
- **Do not over-build for hypothetical future needs.** Decompose only what the page actually uses now.

### 3. Map the checklist to existing platform capabilities

- Existing ontology classes, relations, MetricViews, and Actions: record their names for direct projection binding.
- Missing ontology/capability items: list as prerequisites to build first.
- For official SDK components, asset reuse, CSS appearance overrides, `config`, slots, and custom components, follow the [component and asset reuse order](../panel-authoring/recipes/component-vs-panel-responsibility.md#component-and-asset-reuse-order-authoritative-rule).
- Projections bind only read or write functions: use platform generic reads (`query`, `record`, `form`, `createForm`) with the class as parameter, MetricViews for calculated reads (`MetricChart`, `MetricCard`, `RecordTemplate`), Actions (object-targeted and targetless) for writes, and built-in reads/operations for platform objects.
- Panels handle layout and wiring with normal HTML, CSS (`@container`), Vue, `<two-pane-layout>`, and `<page-header>` + `usePanelFormDraft` (use the default app menu, or the [application frame template](../templates/app-frame/README.md) when entries share state).

### 4. Define the application

Create one entry table per application: path, panel, wired inputs, menu label and group, whether it is in the menu, and who may enter. "Who may enter" states whether the entry opens to all domain members at first publication or which roles get it through permission policies; decide it for entries outside the menu, such as detail pages, too. How entries are written in source: see [GUIDE.md Application source](../../GUIDE.md#application-source).

### 5. Self-check

- List search, filters, sort, and pagination preserve selection; missing or forbidden targets explain the reason in place; cross-member wiring uses `{ output: { member, name, path? } }`.
- Unmount closed/unavailable forms and actions with `v-if`; keep same-object tabs and off-screen lists with `v-show`; confirm before leaving dirty forms (`blocked_unsaved` protects agents).
- Frame-shared state is declared deep-linkable on the frame and passed into content panels via entry `inputs`.
- Verify every original page action maps to a projection/operation, zero business rules remain in UI buckets, no component fetches APIs directly, no selection is hardcoded, and every entry users must reach (including detail pages outside the menu) has its admission decided.

### 6. Deliverables

- One decomposition sheet per page.
- One summary of missing ontology items, logic moving to capabilities, and any last-resort custom components.
- The application entry table.

See [examples](references/example.md).

## Common mistakes

| Mistake | Correct approach |
| --- | --- |
| Treating an entire page as one big component | A page is a panel composed of data-bound projections |
| Hardcoding "Order" inside a component | Components only draw; binding "Order" is the projection's job |
| Mutating several fields in UI code on button click | Model as one Action in the capability layer triggered by the button |
| Duplicating a component for minor visual or config variations | Reuse one component: CSS/theme tokens for appearance, separate projection `config` for behavior/data |
| Storing app-wide state like "current term" inside one page | Place it in the application frame panel and pass via entry `inputs` |
| Deciding admission only for menu entries and leaving out detail pages reached by navigation | Decide who may enter every entry users must reach; being in the menu has nothing to do with admission |
