# Connect a graph and its relations

Inspect the graph and relation data ports in the component reference and the named reads in `panel type`.
Panels consume relationship identities and endpoints only; never declare the physical realization of `fk`, `n:n`, or `graph` in panel source. Read the `n:n` bridge mapping from `ontoplato-model-builder` `get-ontomap`.
When naming object types in a graph or picker, use the record or option label from the ontology model.
Use the raw `showName` when editing the object type.

Share one public selection between the graph and its relation list. A type graph declares it as an `object-union`,
which admits one object of a type in the listed ontology layers, the explicit `objectTypes`, or both; the value has
`className` and `primaryKey`:

```json
{
  "selected": {
    "type": {
      "kind": "object-union",
      "layers": ["fact", "capability", "governance", "product"],
      "objectTypes": ["platform:OntologyType"]
    },
    "deepLink": true
  }
}
```

Each projection (`InstanceGraph`, `ObjectRelations`) declares `selected` in both `inputs` and `outputs`, and each
placement wires `inputs.selected` and `outputs.selected` to that state, which keeps the two selections in sync. Map the
relation list's `neighbors` read parameter `node` to its `selected` input (`"params": { "node": { "input": "selected" } }`).
The relation list also writes `start` and `visibleRelationKinds`; wire `visibleRelationKinds` only to a state of the
port's type on the component page. Its read-only outputs include `status`, `edgeCount` and `label`.
Clearing `ObjectList` checks writes `[]`. If those checks filter the graph, map `[]` to `null` when clearing the filter
should show all nodes. An explicit empty array makes the graph show an empty set.

For custom `nodes` + `edges` graphs (`RecordGraph`), double-clicking a node or edge selects it and emits `choose` with
its `{ className, primaryKey }` reference — matching `ObjectList`'s `@choose` activation event. See
`sdk read docs/components/RecordGraph.md`.
