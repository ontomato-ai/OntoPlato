# Customer `ObjectType` forms and targetless Actions

Customer ontology classes (such as `Student`, `Course`, `Order`) support standard `ObjectForm` editing and creation
through the platform's generic `form` / `createForm` reads paired with published `Action`s. Each example below is a
projection file in `projections/<projectionId>.json`, placed from `panel.json` (see [FIELDS.md](../FIELDS.md)).

### 1. Edit an existing customer object (`ObjectForm` + object-targeted `Action`)

- Declare an object `target` input, read `form` from `source: { "object": { "input": "target" } }`, and bind a write
  `Action` under `operations.save` with `target: { "input": "target" }`. The placement wires `inputs.target` to the
  selected-object state.
- **Editable fields are strictly governed by the bound save `Action` and its parameter wiring:**
  - Any Action parameter not explicitly listed in `params` connects directly by the same name to form field `/<param>`.
  - Use `{ "formField": "/pointer" }` to map a differently named or nested form attribute to an Action parameter.
  - Use `{ "formFields": { "key": "/pointer", ... } }` to pack multiple form fields into a JSON object Action parameter.
  - Use `{ "literal": value }` or `{ "input": "portName" }` for fixed or input-sourced parameters.
  - **Attributes not accepted by the bound Action are automatically rendered read-only.** Make sure your save Action's
    parameters cover every attribute you want users and agents to edit.
  - **Clearing nullable fields:** Clearing a previously populated nullable field explicitly submits `""` (or `"null"` for
    JSON parameters) so intentional clears are never dropped. Text attributes cannot yet tell database `NULL` from `""`.

```json
{
  "name": "Student form",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:ObjectForm",
  "inputs": { "target": { "kind": "object", "objectType": "Student" } },
  "outputs": {},
  "data": {
    "form": { "source": { "object": { "input": "target" } }, "read": "form", "params": {} }
  },
  "operations": {
    "save": {
      "operation": { "kind": "Action", "id": "action-update-student" },
      "target": { "input": "target" },
      "params": {
        "student_name": { "formField": "/name" },
        "profile": { "formFields": { "grade": "/grade", "note": "/remark" } }
      }
    }
  },
  "config": { "actions": "none" }
}
```

Its placement: `"studentForm": { "target": { "projectionId": "<student-form-projection-id>" }, "inputs": { "target": { "state": "selected" } } }`.

### 2. Create a customer object or run a global Action (targetless `Action`)

- Targetless customer Actions (creating a new object, importing, batch generation, etc.) do **not** invent a new `kind`.
  In the author type table, they live once at the top level under `operations` keyed uniquely by Action ID, with
  `target: { source: "none" }` and `affects: ["Order", ...]` for discovery and automatic post-write refresh.
  - `panel type <ObjectType>` directly lists top-level targetless Actions whose `affects` include `<ObjectType>` under
    `targetlessOperations` (annotated with `targetless: true` and `callTarget: null`); run `panel type --all` to inspect
    every top-level targetless Action (including ones that did not declare `affects`).
- **Example A — `ObjectForm` in create mode bound to a targetless `Action`** (no target input; the operation has no
  `target`):

```json
{
  "name": "New order",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:ObjectForm",
  "inputs": {},
  "outputs": {},
  "data": {
    "createForm": { "source": { "type": { "kind": "ObjectType", "id": "Order" } }, "read": "createForm", "params": {} }
  },
  "operations": {
    "save": {
      "operation": { "kind": "Action", "id": "action-create-order" },
      "params": { "customer_name": { "formField": "/customer" } }
    }
  },
  "config": { "actions": "create-only" }
}
```

- **Example B — `OperationButton` bound to a targetless `Action`:** declare no target input and omit the operation's
  `target`. When the Action declares `values` parameters, clicking the button automatically opens the parameter
  collection dialog, validates inputs, confirms, and dispatches with `target: null`:

```json
{
  "name": "New order button",
  "description": "",
  "visibility": "domain",
  "componentId": "@ontomato/sdk:OperationButton",
  "inputs": {},
  "outputs": {},
  "operations": {
    "create": { "operation": { "kind": "Action", "id": "action-create-order" } }
  },
  "config": { "operation": "create", "label": "New Order", "type": "primary", "icon": "plus" }
}
```

An object-targeted `OperationButton` is shown in [Invoke owner operations](invoke-owner-operations.md).

### 3. After creation (`@saved`)

`saved` carries `{ className, primaryKey }`. The key is the create owner's reported `created` identity
(`{ kind: "success", created: { objectType, primaryKey } }`, carried as `operation.created`) and is `null` when the
owner reported none; plain result text and `affected.objects` carry no create identity.

1. **With a key:** close the create dialog and select or open the new object's detail
   (`panelAddress(DETAIL_PATH, { selected: saved.primaryKey })`).
2. **Without a key:** close or reset the create form or dialog and let `affected.objectTypes` (`affects`) refresh sibling
   lists and metrics (humans and agents alike). To jump straight to the new record, have the Action owner return the
   created identity in the capability layer.

### 4. Current capability boundaries (customer forms & targetless Actions)

1. **Restricted data-scope grants reject targetless creates (`ACTION_TARGET_OUT_OF_SCOPE`):** If a role is granted a
   targetless create Action only under a restricted data scope (rather than unrestricted scope), the owner rejects
   execution with `ACTION_TARGET_OUT_OF_SCOPE` for both humans and agents alike.
2. **Missing `affects` skips post-create auto-refresh:** If a create Action omits `affects` (the affected object types),
   lists and metrics for that class will **not** auto-refresh after creation. Always declare `affects` on create Actions.

### 5. Cross-member write submitting a form draft

When an operation declared on **another** member submits a form member's current draft, map that operation's local name
to the form member in that member's placement, `"operationDrafts": { "<operation>": { "slot": "<formMemberKey>" } }`, so
the platform and agents know which form draft is being submitted.
