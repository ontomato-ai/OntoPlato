# Select a child record and read from its parent

Use the [child-object field and value shapes](../RUNTIME.md#child-objects) for child selection, alongside a parent object
state for the parent's reads. Give the reading projection an object input for the parent, use it as the read's
`source: { "object": { "input": "<port>" } }`, wire that input to the parent state in the placement, and map any required
child/source parameters in `data.<name>.params` (see [FIELDS.md](../FIELDS.md)). To write an `ObjectList`'s `selected`
output to a `child-object` state, the parent type must declare the collection in `childCollections`, and the owner's read
must describe the child rows. Point a column at the owner's `kind: "child-reference"` field or array of such
references. `@navigate-child` emits the resolved `{ parent, collection, primaryKey }` reference and the column key. Update
the matching child selection or code segment and its tab together with `instance.state.setState`.
