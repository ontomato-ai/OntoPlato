<!-- Generated from the panel authoring contract by pnpm --filter @ontomato/contracts generate:panel-authoring-reference. -->
# Application source fields

An application source tree places each owned panel in `panels/<panelId>/` and each owned projection in
`projections/<projectionId>.json`. A panel is `panel.json` and `panel.html`, with optional `panel.mjs`, `panel.css`
and `recipes.md`. `panel.json` places members; the projection file says what each member draws, reads and runs.

## Panel descriptor (`panels/<panelId>/panel.json`)

| Field | Required | Value |
| --- | --- | --- |
| `name` | Yes | Display name of the panel. |
| `description` | Yes | Panel description (may be `""`). |
| `visibility` | Yes | `"private"` or `"domain"`. `publicationAccess` is not accepted here. |
| `manifest` | Yes | `{ state, members, components? }`; write `{}` for an unused `state` or `members`. |
| `content` | No | Only `content.messages`: locale-keyed flat message tables (`{ "en": { "panel.name": "…" }, "zh-CN": { … } }`) read by `t(key, params)`, `labelKey`-style config keys and `prefillKey`. |
| `theme` | No | `{ light?, dark? }` map of overridable `--sdk-*` theme token values (never `--el-*`). |
| `template` | No | Marks the panel as a reusable template. |

A legacy single-panel root omits `name`, `description` and `visibility`; its `registration.json` supplies them.

| `manifest` field | Required | Value |
| --- | --- | --- |
| `state` | Yes | Typed public state fields, by name (table below). |
| `members` | Yes | Member key → placement (table below). The key is the `slot` of `<projection>` in `panel.html`. |
| `components` | No | Vue tag name → author-registered component ID (`domain-component:<uuid>`), for components used inside Vue slots without being projections. |

## State field (`manifest.state.<name>`)

| Field | Required | Value |
| --- | --- | --- |
| `type` | Yes | The value's type: `{ "kind": "scalar", "type": "string" \| "number" \| "boolean" \| "date" }`, `{ "kind": "object", "objectType" }`, `{ "kind": "object-union", "objectTypes"?, "layers"? }`, `{ "kind": "child-object", "parentType", "collection" }`, `{ "kind": "list", "items" }` (items: scalar, object or object-union), `{ "kind": "json" }`, `{ "kind": "placement", "candidates" }` or `{ "kind": "grid-layout" }`. The `upload-receipts` type is reserved for upload output wiring without a panel state field. |
| `default` | No | Initial value; it must match `type`. Without it the field starts as `null`. |
| `deepLink` | No (`false`) | `true` carries the field in the page address as its own query parameter. Which fields may set it: [URL parameters](recipes/url-parameters.md). |
| `external` | No (`false`) | `true` exposes the field as an input and output port of this panel: a panel that places it with `target: { panelId }` wires it in `inputs`/`outputs`, and an application entry sets it through `panelUses[].inputs` (`{ literal }` or `{ frameState }`). |
| `personal` | No (`false`) | `true` keeps the field's value for each reader and restores it when the reader opens the panel again; the address and the entry's inputs still win. |
| `leaveWhenRemoved` | No | Only on an `object` or `object-union` field holding what a detail page is about: the name of a `string` state field (usually an `external` `catalogPath` the application entry sets) holding the address the page opens once a write this panel runs reports that object removed. A cancel, refusal or failure, a removal of another object, a write from another page, and a receipt arriving after the page moved on stay put. |

## Projection file (`projections/<projectionId>.json`)

| Field | Required | Value |
| --- | --- | --- |
| `name` | Yes | Display name of the projection. |
| `description` | Yes | Projection description (may be `""`). |
| `visibility` | Yes | `"private"` or `"domain"`. |
| `componentId` | Yes | `@ontomato/sdk:<Component>` from the SDK catalogue, or `domain-component:<uuid>`. |
| `inputs` | Yes | Input port name → type (same `type` values as state). Reads, read parameters and operations take a value from one of these with `{ "input": "<port>" }`. Write `{}` when none. |
| `outputs` | Yes | Writable output port name → type, for the component's catalogue outputs this projection lets a placement write back (for example `ObjectList` `selected`). Give the concrete type where the catalogue says `@binding`. Write `{}` when none. |
| `data` | No (`{}`) | Datum name (from the component page) → `{ source, read, params }`. `source` is `{ "type": { "kind": "PlatformObjectType" \| "ObjectType" \| "Relationship", "id" } }` or `{ "object": { "input": "<port>" } }` (or `{ "object": { "literal": { className, primaryKey } } }`); `read` is a read name from `panel type`; each `params` value is `{ "literal": value }` or `{ "input": "<port>" }`. |
| `operations` | No | Local operation name → `{ operation, target?, params? }`. `operation` is `{ "kind": "PlatformOperation" \| "Action", "id" }`; `target` is `{ "input" }`, `{ "literal" }`, `{ "row": true }` or `{ "rowField" }` (omit it for a targetless Action); each `params` value is `{ "literal" }`, `{ "input" }`, `{ "row": "primaryKey" \| "label" }`, `{ "rowField" }`, `{ "formField": "/pointer" }` or `{ "formFields": { key: "/pointer" } }`. |
| `config` | Yes | The component's fixed configuration: only keys its page (`sdk read docs/components/<Name>.md`) lists. Write `{}` when none. |
| `marketInputNames` | Owner supplied | Input titles and localized names the installing application records for unmapped inputs. |
| `conversationEntry` | No | For `ConversationEntry` and `AgentChat`: `{ target, prefill? or prefillKey?, submit?, newSession? }` with `target` `{ "kind": "page-default" }`, `{ "kind": "id", "id" }` or `{ "kind": "preset", "agentKind" }`. |

## Member placement (`manifest.members.<member>`)

| Field | Required | Value |
| --- | --- | --- |
| `target` | Yes | What stands here: `{ "projectionId" }` (a projection file of this application, or a registered projection), `{ "panelId" }` (a nested panel), `{ "fromState", "candidates" }` (the projection or panel a `placement` state field holds) or `{ "fromPlatform": "currentEntry", "candidates": { "rule": "applicationEntry" } }` (an application frame's current entry). |
| `inputs` | No | Port name → `{ "state" }`, `{ "state", "field": "primaryKey" \| "objectType" }`, `{ "literal": value }` or `{ "output": { "member", "name", "path"? } }`. The port is an input the projection declares, a read parameter its `params` leave unmapped, or an `external` state field of a nested panel. |
| `outputs` | No | Port name → `{ "state" }`: writes the value back to that state field. The projection must declare the port in its `outputs` (or the nested panel as an `external` field), and the state field's `type` must accept the port's type. |
| `theme` | No | `{ light?, dark? }` `--sdk-*` token overrides for this placement. |
| `upload` | No | Stage-only FileUploadControl: `{ member, operation, input }` identifies the sibling member, local operation name and upload input pointer. It publishes `receipts` without running the operation. |
| `readOperationInputs` | No | Read operation name → `{ parameters, draft?, bindingId? }` for an operation that reads a form draft; `draft` is `{ "slot": "<form member>" }`. |
| `operationDrafts` | No | Write operation local name → `{ "slot": "<form member>" }`: the form member in this panel whose draft the operation submits. |

## Ports

- A value the member reads comes from its placement's `inputs`. A value it writes reaches panel state only through
  the placement's `outputs.<port>: { "state": "<field>" }`, and only for a port the projection declares in `outputs`.
  A port the member both reads and writes, such as a list's `search`, is declared and wired on both sides.
- A component's read-only outputs (`readOnlyOutputs` on its page, such as `ObjectList` `listed` and `total`) are not
  declared in the projection: read them in `panel.mjs` with `usePanelOutput(member, name)`, or pass one to another
  member as `inputs.<port>: { "output": { "member", "name", "path"? } }` (`path` is a JSON Pointer into the value).

- Declare the uploader's `receipts` output and the receiving input as `upload-receipts`. Bind the whole output
  to a `stagedFiles` read parameter. Reading preserves the same staged selection for later submission.

## Where a member's value is written

| Written at | It holds |
| --- | --- |
| the projection's `config` (`projections/<projectionId>.json`) | the fixed configuration: columns, labels, layout, sizes |
| `:values` on `<projection>` in `panel.html` | the same configuration keys, for the ones that change with the page (disabled while the draft is dirty, the title being edited); a key written in both places fails the offline check |
| the placement's `inputs` and `outputs` in `panel.json` | the declared ports, read from and written back to panel state, another member's output or a literal |
| `:inputs` on `<projection>` in `panel.html` | only the ports the component catalogue lists as inputs, and only inside another component's scoped slot |

A placement that carries `:inputs` is drawn as an instance of its own: it does not share the member's registration,
form draft or published outputs with the rest of the panel. That is how a row's detail or an array item gets its own
data, and it is not a way to pass a value — a value that follows the page goes in `:values`.

## Complete example

A customer list whose selected row is shown beside it. The list writes its `selected` output to the panel's
`selected` state; the summary reads that state as its `target`.

`panels/customers/panel.json`:

```json
{
  "name": "Customers",
  "description": "Browse customers and show the selected one",
  "visibility": "domain",
  "manifest": {
    "state": {
      "selected": {
        "type": {
          "kind": "object",
          "objectType": "Customer"
        },
        "deepLink": true
      }
    },
    "members": {
      "list": {
        "target": {
          "projectionId": "3f6d2c1a-8b4e-4a7f-9c2d-5e1b0a9f8c71"
        },
        "outputs": {
          "selected": {
            "state": "selected"
          }
        }
      },
      "summary": {
        "target": {
          "projectionId": "a2c4e6f8-1b3d-4f5a-8c7e-9d0b2a4c6e81"
        },
        "inputs": {
          "target": {
            "state": "selected"
          }
        }
      }
    }
  },
  "content": {
    "messages": {
      "en": {
        "panel.name": "Customers"
      },
      "zh-CN": {
        "panel.name": "客户"
      }
    }
  }
}
```

`panels/customers/panel.html`:

```html
<div id="app" class="customers">
  <projection slot="list"></projection>
  <projection slot="summary"></projection>
</div>
```

`projections/3f6d2c1a-8b4e-4a7f-9c2d-5e1b0a9f8c71.json`:

```json
{
  "name": "Customer list",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:ObjectList",
  "inputs": {},
  "outputs": {
    "selected": {
      "kind": "object",
      "objectType": "Customer"
    }
  },
  "data": {
    "rows": {
      "source": {
        "type": {
          "kind": "ObjectType",
          "id": "Customer"
        }
      },
      "read": "query",
      "params": {}
    }
  },
  "config": {
    "layout": "table",
    "columns": [
      {
        "key": "name"
      },
      {
        "key": "city"
      }
    ]
  }
}
```

`projections/a2c4e6f8-1b3d-4f5a-8c7e-9d0b2a4c6e81.json`:

```json
{
  "name": "Customer summary",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:ObjectSummary",
  "inputs": {
    "target": {
      "kind": "object",
      "objectType": "Customer"
    }
  },
  "outputs": {},
  "data": {
    "record": {
      "source": {
        "object": {
          "input": "target"
        }
      },
      "read": "record",
      "params": {}
    }
  },
  "config": {}
}
```

Columns omit `labelKey`: a column is named by the owner's field label, and `labelKey` only renames it.

## Form controls and operation inputs

- `choice-matrix` locks individual rows with `disabled: boolean` and `disabledReason: string | null`. Supply a reason for a disabled row and `null` for an enabled row. Field-level `readOnly` applies to the whole field.
- Owner forms (`panelFormDescription`) and individual fields (`panelFormField`) may declare `submitOn?: "manual" | "blur" | "change"` (default `"manual"`; field overrides form). Fields with `"blur"` or `"change"` submit single-field saves automatically on blur or change; agent `fill_form` routes auto-submitting fields through the registered save confirmation flow.
- `select` supports `presentation: "dropdown" | "radio" | "checklist" | "tree" | "cascade"` and `presets`. Use `cascade` for a single choice whose options fall into one level of groups: each option names its group with a one-entry `groupPath`, the first column lists the groups and the ungrouped options, and the second the options of the group pointed at; the value is still the chosen option's own `value`. The `text` control supports `variables` and marks secret input with `secret: true`. Its `presentation: "markdown"` draws the same string as a Markdown editor of at least six rows that counts its characters; the value stays the owner's plain string. Operation input schema properties can also declare `secret: true`.
- In `OperationButton`, bind each top-level `inputSchema` property that the button should supply, including optional properties. `OperationInputDialog` prompts for any unbound properties. To omit an optional value, bind a scalar state whose default is `null`.
- Use `ObjectList.config.rowActions` for per-row operations. It supports `hideWhenUnavailable` and the host's one-time secret delivery.

## Platform built-in panel shorthand

Platform built-in panels and legacy single-panel registration material may write a member inline in `panel.json`;
the offline check expands it into a projection and a placement. An application source tree rejects inline members.
`state` maps a writable port or read parameter to a state field and expands to both inputs and outputs; `inputs`
binds explicit sources; the shorthand has no `outputs` key.

| Field | Required | Value |
| --- | --- | --- |
| `id` | No | Stable projection ID written by registration or by the offline check for a packaged panel. Keep it when renaming or moving the member. |
| `component` | Yes | Component name from the released SDK catalogue. Use its package-qualified ID if the name is ambiguous. |
| `type` | No | Default owner type ID from the type table for this member's reads and operations. |
| `target` | No | Panel state field holding the target object (or object list), or {fromSlot: true} when supplied by an enclosing Vue slot via <Projection :inputs="{ target: ref }">. |
| `data` | No | Map the component's datum names to owner reads. Use a read name or {read, type?, params?}. Each params value is {state: stateName}, {state: stateName, field: primaryKey or objectType}, {literal: value}, {output: {member, name, path?}} for another member's read-only output, or {fromSlot: true}. |
| `upload` | No | Stage files with FileUploadControl for a sibling operation. Set { member, operation, input } and bind the receipts output to a read parameter that accepts staged files. |
| `operation` | No | Single operation ID from the owner's entry in the type table. |
| `operationParams` | No | Bind input parameters for `operation` to {literal: value}, {state: fieldName}, {input: portName}, {row: 'primaryKey' \| 'label'}, {rowField: fieldKey}, {formField: '/fieldPath'}, or {formFields: {key: '/fieldPath'}}. |
| `operations` | No | Map local operation names to owner operations (e.g. row actions on ObjectList or multiple actions on ObjectHeader). Each value is an operation ID or {operation, type?, target?, params?, draft?} where target may be 'row', {rowField: key} when the target is a field of the clicked row, {state: fieldName}, or {literal: ref}, and draft names a form member in this panel. Omit target on an ObjectList placement to address the clicked row. |
| `draft` | No | Form member key in this panel. Required when the declared read operation takes a draft; optional on a write operation to submit that form member's draft. |
| `parameters` | No | Parameters for a draft read operation. Use {state: fieldName}, {formField: {slot, path}}, or {fields: {parameterName: source}}. Defaults to an empty object. |
| `bindingId` | No | Optional binding ID for a draft read operation, from {state: fieldName} or {formField: {slot, path}}. |
| `state` | No | Map typed component port names or owner read parameter names to panel state fields. |
| `inputs` | No | Explicit projection input bindings: {state: stateName}, {state: stateName, field: primaryKey or objectType}, {literal: value}, {output: {member, name, path?}}, or {fromSlot: true} when supplied by an enclosing Vue slot. |
| `config` | No | Component configuration from the released SDK catalogue. |
| `agent` | No | Required for ConversationEntry. Use "page-default", {kind:"id", id}, or {kind:"preset", agentKind}. |
| `prefill` | No | ConversationEntry text placed in the page composer without sending it. |
| `prefillKey` | No | ConversationEntry opening sentence as a key in this panel's content.messages, read in the reader's language. Use it instead of prefill in a panel shipped to several languages. |
| `submit` | No | ConversationEntry flag to submit non-empty prefill immediately on a reader click. |
| `newSession` | No | ConversationEntry flag to start a fresh conversation session on a reader click. |
| `sourceCard` | No | Optional for MetricChart. Use {dashboardId, cardId} to bind an existing dashboard card through the chart owner, or omit it and bind MetricChart data directly. |
| `name` | No | Projection display name. Defaults to the member name. |
| `description` | No | Projection description. Defaults to the member name. |

- For an `operationParams` state binding, use a scalar state directly. To pass a reference's primary key, use `watch` in `panel.mjs` to extract `primaryKey` into that state. The `{ state, field: "primaryKey" }` read-parameter shorthand is unavailable in `operationParams`.
- `OperationButton` targets cannot come from `{ fromSlot: true }`.
