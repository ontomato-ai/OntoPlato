# Two-entry catalog → single-row `<page-header>` detail + centered create dialog

Starter for a management application with a multi-column catalog and a full-width detail. This README owns the
catalog → detail pattern. The template binds the platform type `platform:AgentDefinition`.

- **Catalog entry (`panels/template-two-entry-catalog/`)** appears in the application menu. Its `<page-header>` has a
  top-right primary `+ New …` button. On row click (`@choose`), the full-width `ObjectList` navigates to the detail entry
  with `navigate(panelAddress(DETAIL_PATH, { selected: item.primaryKey }))`. The New button sets the public state
  `creating` (not written to the address) to open a centered `<sdk-dialog>`. The dialog mounts `createForm` with
  `v-if="creating"` (`config.actions: "create-only"`) and shows only the required fields (here `/name`). The form's
  `@saved` carries the key from the owner's `created` receipt: close the dialog, and open the new object's detail when a
  key was reported.
- **Detail entry (`panels/template-two-entry-detail/`)** stays out of the menu with `inMenu: false`. It opens from the
  catalog or a direct link `?selected=<primaryKey>`, also at narrow widths. A single-row `<page-header>` holds Back, the
  title, and Discard and Save wired to `usePanelFormDraft("form")`. Two equal-height cards form a two-column `@container`
  grid that collapses to one column below `850px`. Back calls `navigateBack(CATALOG_PATH)`: the host confirms unsaved
  edits, returns to the in-platform previous page (or `CATALOG_PATH` on a direct open), and the catalog keeps its state
  and refreshes its list. A missing or forbidden record is shown in place. The form mounts only when the record is ready.

Both entries have `names`. The detail entry sets `inMenu: false` and `detailOf: "template-two-entry-catalog-use"`, so its access follows the catalog entry and the first publish's `initialOpenEntryIds` lists only the catalog entry; entry and admission rules are in [Application source](../../../GUIDE.md#application-source).

Closing the dialog, Back and Escape all confirm a dirty form first. Unmount closed or unavailable forms and actions with
`v-if`. Use `v-show` only to keep something mounted while it is merely hidden (as in step 3 below).

For conversational creation, the catalog's `recipes.md` tells the assistant to `present` the catalog entry with
`creating: true` and then `fill_form` on `createForm`. To start that conversation from the page, add a
`ConversationEntry` to the catalog header (see [conversation entries](../../panel-authoring/recipes/conversation-entries.md)).

## Check the application source

```sh
template="<this-skill>/references/templates/two-entry-catalog-detail"
node <this-skill>/scripts/ontomato.mjs panel check "$template"
```

After publishing through Application Builder, open `/applications/app-template-two-entry/catalog`.

## Adapt to a customer ontology class or another platform type

1. Inspect the type with `node <this-skill>/scripts/ontomato.mjs panel type <type-id>`.
   - For a customer ontology class (for example `Student`), bind the generic reads `query`, `record`, `form` and
     `createForm` listed by `panel type <class>`, an object-targeted write `Action` for edit, and a top-level targetless
     `Action` (`target: { source: "none" }`) for create. See
     [customer object forms and Actions](../../panel-authoring/recipes/customer-object-forms-and-actions.md).
   - For a platform type (for example `platform:Relationship`), bind its built-in reads and operations.
2. Add `config.columns` (and optional `valueMap` / `rowActions`) in the projection referenced by the catalog's `list` member.
3. To add Delete:
   - Add an `@ontomato/sdk:OperationButton` projection under `projections/` with an object input `target`, the owner's
     delete operation under `operations` with `target: { input: "target" }`, and
     `config: { operation: "<its local name>", hideWhenUnavailable: true }`.
   - In the detail `panel.json`, add the member `remove` with `target: { projectionId: "<that ID>" }` and
     `inputs: { target: { state: "selected" } }`.
   - In the detail `panel.mjs`, add `onDeleted(outcome)` that calls `navigateBack(CATALOG_PATH)` when
     `outcome?.kind === "success"`, and return it from `setup`.
   - Place `<projection v-show="selectedKey && ready" slot="remove" @done="onDeleted">` in `<template #actions>`.
     A successful delete clears the `selected` state that held the removed object, so `v-show` keeps the button mounted
     until `@done` navigates. Unmount actions that are invalid in the current mode with `v-if`, or gate them with
     `usePanelOperation(..., { available })`.
4. Update IDs, `CATALOG_PATH` / `DETAIL_PATH` and `application.json` to match your application ID.

To reuse the pair in another application, see
[reuse a catalog and detail across applications](../../management-pages.md#reuse-a-catalog-and-detail-across-applications).
