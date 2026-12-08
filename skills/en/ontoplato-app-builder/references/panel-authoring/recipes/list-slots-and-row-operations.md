# Custom list columns, row detail, and per-row operations

Use `ObjectList`'s built-in `config.rowActions` for per-row operation buttons and local buttons (dialog/navigation),
and standard Vue slots (`#cell-<key>`, `#cell`, `#actions`, `#row-detail`, `#card`, `#empty`) to customize a piece of
the list without replacing the whole table.

- **Columns:** a column is named by the owner's field label; add `labelKey` only to rename it.
- **Action layout:** `rowActions.items` holds operations (`kind: "operation"`, `operation` naming a local operation of
  the projection) or local actions (`kind: "local"`, `id`, optional `to`), gated by `when` and `disabledWhen` on owner
  fields. Unavailable operations stay disabled with the owner's reason unless `hideWhenUnavailable` is set. Item and
  action-column options are on `sdk read docs/components/ObjectList.md`.
- **Rowless slots & events:** `ObjectList` never passes raw `row` objects to panel slots or events.
  - `#cell-<columnKey>` and `#cell` receive `{ ref, index, column, value, displayText, tone, operations, runOperation }`
    — pass only `value` / `displayText` / `tone` to your display component; never read raw row record fields or calculate in the
    template.
  - `#actions` receives `{ ref, index, operations, runOperation }`.
  - `#row-detail` receives `{ ref, index, collapse }` — pass `:inputs="{ target: ref }"` to a nested projection that
    declares an object `target` input.
  - `#row-detail` expansion supports `rowActivation: "click" | "dblclick" | "expand"` (with `"expand"` toggling inline
    detail on whole-row click or `Enter`/`Space` with a trailing chevron and dirty-form leave confirmation) and
    controlled `expandedKeys` (`v-model:expandedKeys`, or the `expandedKeys` input and output wired to public state for
    deep links or `present`). Use a drawer or detail projection bound to public selection when a separate full-detail
    editor is preferred.
  - `runOperation(localName, overrides?)` only accepts parameters declared on that row operation's allowlist.

`panels/<panelId>/panel.json` excerpt:

```json
{
  "manifest": {
    "state": {
      "selected": { "type": { "kind": "object", "objectType": "Order" }, "deepLink": true }
    },
    "components": {
      "status-pill-cell": "domain-component:11111111-1111-4111-8111-111111111111"
    },
    "members": {
      "orders": {
        "target": { "projectionId": "<orders-projection-id>" },
        "outputs": { "selected": { "state": "selected" } }
      },
      "rowDetail": { "target": { "projectionId": "<row-detail-projection-id>" } }
    }
  }
}
```

`projections/<orders-projection-id>.json`:

```json
{
  "name": "Orders",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:ObjectList",
  "inputs": {},
  "outputs": { "selected": { "kind": "object", "objectType": "Order" } },
  "data": {
    "rows": { "source": { "type": { "kind": "ObjectType", "id": "Order" } }, "read": "query", "params": {} }
  },
  "operations": {
    "cancel": { "operation": { "kind": "Action", "id": "order.cancel" }, "target": { "row": true } }
  },
  "config": {
    "columns": [
      { "key": "order_no", "width": "240px" },
      { "key": "status", "kind": "tag", "width": 120 }
    ],
    "rowActions": {
      "maxVisible": 2,
      "items": [
        { "kind": "local", "id": "edit", "labelKey": "action.edit" },
        { "kind": "operation", "operation": "cancel", "when": { "field": "status", "equals": "open" } }
      ]
    }
  }
}
```

`projections/<row-detail-projection-id>.json`:

```json
{
  "name": "Order row detail",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:ObjectSummary",
  "inputs": { "target": { "kind": "object", "objectType": "Order" } },
  "outputs": {},
  "data": {
    "record": { "source": { "object": { "input": "target" } }, "read": "record", "params": {} }
  },
  "config": {}
}
```

```html
<projection slot="orders" @row-action="onRowAction">
  <template #cell-status="{ value, displayText, tone }">
    <status-pill-cell :value="value" :text="displayText" :tone="tone"></status-pill-cell>
  </template>
  <template #row-detail="{ ref }">
    <projection slot="rowDetail" :inputs="{ target: ref }"></projection>
  </template>
</projection>
```

For `ObjectForm`, place field-level pickers or custom inputs inside `#field-<dotPath>` (for example `#field-skills`,
`#field-settings.mode`, or `#field-items.*.skillId` for array rows). `ReferencePicker` and `RecordGraph`
connect automatically to the enclosing form field; `ReferencePicker` also provides in-place Retry on choice-read
failure and optional `refreshable: true` for manual choice refresh.

Prepare the domain component (with a `component.json`, `component.html`, and optional `component.mjs`) and check the application source. A slot-only component mounted via `manifest.components` omits `declaration.data`; top-level `description` and `declaration.visibility` are not accepted, `ports` requires `{ props, events, slots }`, and `config`/`operations` are arrays:

```json
{
  "name": "StatusPillCell",
  "publicationAccess": { "kind": "domain" },
  "declaration": {
    "role": "presentation",
    "meaning": "Compact status pill inside ObjectList cell slots",
    "config": [],
    "inputs": {},
    "outputs": {},
    "operations": [],
    "ports": { "props": [], "events": [], "slots": [] }
  }
}
```

Publish through Application Builder after preview and confirmation.

```sh
node <this-skill>/scripts/ontomato.mjs component register ./status-pill-cell
node <this-skill>/scripts/ontomato.mjs panel check ./my-app
```
