# Rail defaults (`builtin-product-rail-defaults`)

Settings panel where a domain administrator chooses the applications and agents everyone in the domain sees in the platform rail, and their order. Each reader's own pins follow these defaults in the rail; readers cannot remove a default. Until an administrator changes anything, the domain uses the product's defaults (Task triggers, Object browser, Episteme, Data governance workbench, and the Assistant, Analyst and Knowledge governance agents).

## Common flows

- **Review the defaults**: `defaultApps` and `defaultAgents` list the current defaults in rail order. An item the domain can no longer open (deleted, disabled, or not admitted) stays listed with its reason so it can be removed.
- **Reorder or remove**: each default row's menu offers **Move up**, **Move down** and **Remove from defaults** (`railDefaults.move`, `railDefaults.remove`).
- **Add a default**: `candidates` lists the applications and agents of the application gallery (`platform:RailDefault.candidates`), filtered by the search box; **Add to defaults** (`railDefaults.add`) appends the row to the end of its kind. Applications with a fixed place in the rail (the platform's navigation, builders, ontology, operations and settings) are listed with the action disabled, and rows that are already defaults show **Added** with the action disabled; only enabled agents of the agent platform can be added.
