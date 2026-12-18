# Start a management page

Pick the matching layout from the [page templates](templates/README.md).

- Use a [two-entry catalog and detail](templates/two-entry-catalog-detail/README.md) for a multi-column catalog.
- Use a [list and detail editor](templates/list-detail-edit/README.md) when the list stays beside the editor.
- Use a [table and modal editor](templates/table-inline-modal-edit/README.md) for inline row operations and a tabbed editor.
- Use an [application frame](templates/app-frame/README.md) for a value shared across entries.

Generate a catalog and detail pair from the type table:

```sh
node <this-skill>/scripts/ontomato.mjs panel scaffold platform:AgentDefinition ./agents-panel --id app-my-agent-management
```

The application root has `application.json`, separate catalog and detail directories in `panels/`, and their definitions in `projections/`.
Run `panel check ./agents-panel` and review the owner reads and columns in the candidate.
After publishing through Application Builder, open the catalog at the path returned in `entry`.
Use `panel type <type-id>` to inspect reads and operations:
- For customer ontology classes (e.g., `Student`, `Order`), `panel type <class>` lists the platform's generic reads
  (`query`, `record`, `form`, `createForm`), object-targeted Actions, and top-level targetless Actions whose `affects`
  include `<class>` (under `targetlessOperations`, with `target: { source: "none" }` and `callTarget: null`). Run
  `panel type --all` to inspect all top-level targetless Actions.
- For `platform:*` types (e.g., `platform:Relationship`, `platform:Application`), it lists built-in platform reads and
  operations.

`panel scaffold` generates a detail edit form only for a platform type with a `form.save` operation. When the type
also has a `createForm` read, the catalog gets a create dialog too; with several `form.save` operations, pick one with
`--operation <id>`. A customer ontology class gets a read-only catalog and detail; add its edit and create forms as in
[customer ObjectType forms & Actions](panel-authoring/recipes/customer-object-forms-and-actions.md).
`--operation <id>` also adds a single-record write operation without required inputs as an `OperationButton` in the
detail `<page-header #actions>`, and `--batch <id>` adds a button for checked rows. Repeat either flag to add more.

## Effect and wiring

Ports below are the inputs and outputs a component page (`sdk read docs/components/<Name>.md`) lists: declare them in the projection file's `inputs`/`outputs` and wire them to public state at the panel placement, as in [FIELDS.md](panel-authoring/FIELDS.md#ports).

| Effect | What to write |
| --- | --- |
| Search this list | Set `data.rows` to a read with a `search` parameter (server search), or set `config.searchable: true` on a complete unpaged `panelRecordList` (local text search). |
| Share the search keyword or put it in the address | Declare the list projection's `search` output port and wire it at the placement to a scalar public state (`deepLink: true`); wire the same state to other members whose reads take `search`. |
| Status tabs with counts | Bind `SegmentedControl` `data.counts` and wire its `value` port to a state field; the list read's `status` parameter takes the same field. |
| List counts in headers/toolbars | Read `usePanelOutput("list", "total")` (strictly owner-reported total, `null` when unknown — never fake as `0` or `rows.length`), `loadedCount` (current batch/page rows), or `filteredCount` (local match count on complete unpaged lists only). |
| Pagination | Use a paginated read (`panelRecordQuery`) for `ObjectList.data.rows`; set `config.pageSize` and `config.pagination` (`"pages"` or `"cursor"`) if needed. |
| Server field filters & sort on customer classes | See the customer-class list filters and sorting in [bind read parameters and events](panel-authoring/recipes/bind-read-parameters-and-events.md). |
| Tab strip, dynamic columns, or CSV export | On `ObjectList`, use `config.layout: "tabs"` (with `#tabs-extra`) for a horizontal tab strip; set `dynamicColumns: true` to derive columns from owner `fieldLabels`/`fields`, `showColumnToggle: true` for column visibility, and `exportable: true` for current-page CSV export. |
| Grouped draggable grid (e.g. a personal board's grouped cards) | Use `GroupedGrid` with `data.rows` (and optional parent `data.record` + `groupsField`), `#item` slot, explicit `{ type, operation, target: "row" }` for row actions, and `<projection ref>.refresh()` to refresh a single child member in place. |
| Inline conversation entry page | Set `config.presentation: "inline"` on a `ConversationEntry` projection and set `"pageComposer": "none"` on that entry in `panelUses` to hide the bottom floating composer. |
| Pick items to add in a modal dialog | Use `PickerDialog` with `data.options` or `data.rows` and wire its `open` and `selected` ports to two public states (neither in the address). On confirm, invoke a registered panel operation or write into the form field; put extra controls in `#extra`. See [controls and guardrails](panel-authoring/recipes/controls-and-guardrails.md#pick-items-to-add-with-pickerdialog). |
| Customer class forms & Actions | See [customer ObjectType forms & Actions](panel-authoring/recipes/customer-object-forms-and-actions.md) (field wiring, targetless Actions, clearing semantics). |
| Single operation in `<page-header>` | Bind the operation on an `OperationButton` projection with its `target` taken from the `selected` input (wired to the selection state at the placement), optional `config.hideWhenUnavailable: true`, and place it in `<page-header #actions>`. |
| Batch operation | Run `panel type <type-id>` to confirm the owner operation declares `batch: true`. Wire the list's `checked` port to an object-list state and take the button operation's `target` from the same state. Put the button in `#batch-actions`. |
| Detail header inside split/card views | Use `ObjectHeader` with its `data.record` read and declared `operations` targeting the `selected` input, wired to the selection state at the placement. Read `usePanelOutput("header", "label" \| "status" \| "errorMessage")` and any owner-declared scalar outputs. Pair with `ObjectSummary` (`config.showTitle: false`, optional `config.copyableFields`). |
| Multi-metric KPI or sentence display | Bind `MetricCard` or `RecordTemplate` to a `platform:MetricView` (`data.result`). The platform derives the source object types from the metric's code explanation and refreshes it after writes; nothing to declare. |
| Carry view state in the address | Follow the [public state and `deepLink` rules](panel-authoring/recipes/url-parameters.md#public-state-and-deeplink-rules-authoritative-rule). |

Write the Vue template inside `<div id="app">` in `panel.html`, placing each member with `<projection slot="name">`.
Write layout in normal HTML, CSS, and Vue (or `<two-pane-layout>` for master-detail split panes) using platform design tokens (`--page-gutter`,
`--page-content-gap`, `--spacing-*`, `--sdk-border-color`) and CSS `@container` for responsive layouts. In `panel.mjs`,
call `mountPanel` with `usePanelContext`, `usePanelFormDraft`, and (when needed) `usePanelBack`. Put
assistant guidance in `recipes.md`.

Keep an explicitly selected object in place on missing or forbidden reads. Keep selection through list search,
filters, sort and paging. Close a dirty form through the panel's confirmation first. See
[availability and narrow containers](panel-authoring/recipes/availability-and-narrow-containers.md)
and [projection outputs](panel-authoring/recipes/projection-outputs.md).

## Guard a form dialog

For a form inside a dialog, follow `panel.html` and `panel.mjs` of the
[table and modal editor template](templates/table-inline-modal-edit/README.md): Cancel, close and Back share one
`usePanelBack` layer (API in [RUNTIME](panel-authoring/RUNTIME.md#usepanelback)), and the form sets
`config.actions: "none"` when the dialog footer owns Save.

## Reuse a catalog and detail across applications

Never hardcode sibling entry paths in a panel: declare `detailPath` on the catalog and `catalogPath` on the detail as
`external: true` string states (`"default": ""`), and wire each application's paths via `panelUse.inputs` (the host
strips wired inputs from the URL). See the [two-entry catalog and detail template](templates/two-entry-catalog-detail/README.md).

## Changing a user's personal board

When the user chose **Edit with an agent** on a personal board tab (`/home?board=<panelId>`) and asks to change that
board, do not register it like a management page or save it with `panels.save`: only the user's own confirmation saves a
personal board. Read the `inputs/personal-board-<panelId>-r<revision>.source.json` the host attached to that message (an
ordinary message never carries one), edit it, run `panel check`, and
write `outputs/boards/<name>.board.json` (the `personalBoards.savePanel` input) for the user to **Review and save board**
on that result. Full steps and examples: [Edit a personal board](panel-authoring/recipes/personal-board-editing.md).
