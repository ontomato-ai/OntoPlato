# Rail defaults (`builtin-product-rail-defaults`)

Settings panel where a domain administrator chooses the applications and agents everyone in the domain sees in the platform rail, and their order. Each reader's own pins follow these defaults in the rail; readers cannot remove a default. Until an administrator changes anything, the domain uses the product's defaults (Dashboards, Task triggers, Object browser, Episteme, and the Assistant, Analyst and Knowledge governance agents).

## Common flows

- **Review the defaults**: `defaultApps` and `defaultAgents` list the current defaults in rail order. An item the domain can no longer open (deleted, disabled, or not admitted) stays listed with its reason so it can be removed.
- **Reorder or remove**: each default row's menu offers **Move up**, **Move down** and **Remove from defaults** (`railDefaults.move`, `railDefaults.remove`).
- **Add a default**: `candidates` lists the applications and agents of the application gallery (`platform:Application.available`), filtered by the search box; **Add to defaults** (`railDefaults.add`) appends the row to the end of its kind. Only applications reached through defaults or pins in the rail (not the platform's navigation, builders, ontology, operations or settings) and enabled agents of the agent platform change what the rail shows.
