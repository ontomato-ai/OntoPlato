# Convert a platform page

Start with the [decomposition checklist](app-standard/references/decomposition.md). Read the existing page and its
business calls. For each read or action, identify the authoritative object type, the service that owns it, the inputs
from the page, the user permission, and what the page shows after success or refusal. Use those facts to look up the
current owner declarations and SDK catalogue. Extend the owner or SDK where a required capability is missing.

## Add a named owner read or operation

The complete sample is the scheduled-task trial in `packages/apps-sdk/examples/panels/schedules-trial/`.
`definitions.mjs` declares its projections over `platform:Trigger` (list, summary, form and run-now button), panels
and applications; `p/` holds a panel with its `recipes.md`; `register.mjs` and its node tests register them through
the platform.

1. At the business owner, identify the existing read or action and its request identity, permission and result.
2. Declare the stable type and read name, target source, required parameters, accepted input types and result shape.
   Bind the actual result contract in the owner's read declaration. The type table derives the result reference,
   schema and meaning from these bindings. Reuse an SDK contract such as `panelRecordQuery` for generic rows.
   For specialized data, name the owner's reference in the component declaration, for example
   `content: { results: ["platform:Action/AnnotatedCode"], required: true }`. A transparent port that passes
   the bound value through uses `results: "fromBinding"`. An old specialized short name is rejected with its replacement.
   The platform resolves the actual placement and passes the viewer identity to the owner. Return the owner's
   read state and field errors in the shared result shape. When introducing a new fixed read parameter name, also add it
   to `PanelData.data["*"].runtimeParams` in `packages/apps-sdk/src/catalogue.ts` so `component-catalogue.node-test.mjs`
   stays green.
3. Declare the operation's ID, input/result shape, target (single `targetType`, or declarative `targetTypes: { platformTypes?, customerObjects? }`
   for multi-target platform operations — never non-serializable callbacks), effect and batch support. For every
   `form.save` write operation, reuse `panelFormSaveInputSchema` from `@ontomato/contracts/panel-projection` (rather than
   hand-writing a `.strict()` schema without `submittedFields`, which `ObjectForm` always sends), and include
   `submittedFields` in unit tests. Connect it to the same owner
   write and authorization for the browser and assistant. Report affected objects or types so relevant reads refresh.
   A create owner must return explicit `created: { objectType, primaryKey }` on its `kind: "success"` receipt
   when it creates an identifiable object. The platform forwards that identity as `operation.created` in the
   completion event. Consumers use it to open the new object. Success without `created` closes the create flow
   without an identity. `affected.objects` is for refresh.
4. Test actual registration, read, confirmation and dispatch through the platform. Cover an admitted target and an
   owner denial. Check the user-visible result and any field error or affected-object receipt.

## Check built-in panels

Build the SDK release from the checkout, then run:

```sh
node <this-skill>/scripts/ontomato.mjs panel check <panel-dir> --builtin --sdk-dir <built-sdk-dir>
```

Use the release directory containing `sdk.json`. In Vitest, call `checkBuiltinPanelSource(directory, checks)`
directly with the contracts checks and the owner draft-read operation IDs derived from the type table. Use
the SDK catalogue and platform type entries when testing projection expansion.

For a component test mounted directly with `panelModuleFor`:

- The direct host routes `ctx.notify` to `ElMessage`. Assert the visible message where feedback is relevant.
- Mock `PanelFormDescription` with `valueSchema`. Select options supply both `disabled` and `disabledReason`.
- Put the form member key in `target: { source: "draft", slot: "form" }` for a `form.save` descriptor.
- For a successful create, set `outcome.created: { objectType, primaryKey }` in the mock response.
  `ObjectForm` takes the `@saved` key from `created`.

## Write the page description's common tasks

In `recipes.md`, describe how to use the declared reads, forms and operations for common tasks. Use the business
owner's rules and actual operation descriptions for the page. For a complete example, see Business Knowledge's
`packages/ontology-manager/resources/builtin-panels/business-knowledge/recipes.md`.

## Add an official SDK component

Use an existing component if its ports already express the interaction. Official components are not divided into
platform-only and application-usable tiers: a component registered in the public SDK catalogue must be usable in
panels, while platform shell assembly pieces that cannot be placed declaratively stay unregistered host internals.
Application requirements must not add application-specific branches to shared conversation pages or shell components;
extend the generic component or owner declaration instead. For a new component, record these five
parts beside its implementation so authors can compose it from the released catalogue.

| Part | What to declare |
| --- | --- |
| Meaning | What the component presents or lets someone do, and the role it plays on a page. |
| Needed data | The named owner results it consumes, their types and how it shows loading, empty, denied and failed reads. |
| Configuration | Display choices the projection can set, with their types and defaults. |
| Inputs | The typed values a placement supplies, such as the currently selected object. |
| Outputs and operations | Events that update panel state, and the owner operations the component can trigger. |

Use `ObjectSummary` as an example of a component with one required record datum and a declared label output.
For a new official component:

1. Expose the component through the SDK public entry, register its template name, and add its catalogue declaration.
   Give it a package-qualified ID for projection registration and declare each accepted datum, input and operation.
2. For a new public read result such as `platform:Action/AnnotatedCode`, register its schema with the read contract and update the
   catalogue entries and catalogue test fixtures that enumerate supported result IDs.
3. Document configuration in the component's `defineProps` JSDoc and declare events and slots on the component.
   The SDK build generates catalogue configuration and component docs from those declarations. For each read-only
   output, declare the port in `readOnlyOutputs` and publish it with `useMemberOutput`. When a component declares both a
   parent `record` datum and a `rows` datum (with `rowType`), type row-oriented ports with `objectType: "@data:rows"` so
   expansion does not fall back to the parent type.
4. Run the SDK catalogue/release checks and a host-level Vue test that mounts a real projection. Verify input and
   output types, loading and owner refusal, declared operations, and the released component reference.
