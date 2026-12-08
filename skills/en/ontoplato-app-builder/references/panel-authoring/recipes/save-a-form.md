# Save a form

An `ObjectForm` projection needs its own save operation, or a sibling write that submits its draft through the sibling
placement's `operationDrafts`. This also applies to a read-only form with `config.actions: "none"`. For a form with its
own save:
- For `platform:*` types, bind the type's declared `form.save` operation (for example `platform:AgentDefinition.save`).
- For customer ontology `ObjectType`s (such as `Student`, `Order`), bind a published write `Action`: an object-targeted
  `Action` for edit (reading `form` from the object `target` input) or a top-level targetless `Action`
  (`target: { source: "none" }`) for create (reading `createForm` from the type), wiring parameter names with
  `{ "formField": "/pointer" }` or `{ "formFields": { ... } }` whenever they differ from form attribute names (see
  [Customer `ObjectType` forms and targetless Actions](customer-object-forms-and-actions.md)).

Fix parent-determined fields with `config.fixedFields`, keyed by the owner's JSON Pointer path. Each value is
`{ "state": "<field>" }` (optionally with `"path": "/primaryKey"` for part of that state's value) or
`{ "literal": value }`. The form shows these fields read-only and includes them in platform form saves; customer Actions
take their values through parameter wiring.

The Save/Discard bar (`config.actions`, `usePanelFormDraft`), sections (`presentation`, `groups`,
`<object-form-fields>`) and the `saved` event are described on `sdk read docs/components/ObjectForm.md` and in
[RUNTIME.md](../RUNTIME.md); owner-declared `submitOn` is in
[FIELDS.md](../FIELDS.md#form-controls-and-operation-inputs). On `@saved`, rely on the SDK's save feedback instead of a
second success `notify`.
