# Offline check and component reference

The installed SDK release includes `docs/components.md` (the compact grouped component overview), per-component single
pages `docs/components/<ComponentId>.md`, `docs/components/ui-primitives.md`, `docs/components/theme-tokens.md`,
`components.json` (the machine-readable catalogue), and `docs/reference.md` (the full `@ontomato/sdk` API reference,
optional — do not read upfront). Open those files directly offline. Online, use
`node <this-skill>/scripts/ontomato.mjs sdk read docs/components.md` and `sdk read docs/components/<ComponentId>.md`.

### Fetch offline check materials from a connected environment

An installed SDK release directory (`$SDK_RELEASE`) only needs three files to run offline checks: `sdk.json`,
`components.json`, and `node/panel-check.mjs`. Download them from the target deployment (plus the author type table so
owner reads, parameters, operations, and Actions are verified):

```sh
mkdir -p "$SDK_RELEASE/node"
node <this-skill>/scripts/ontomato.mjs sdk read sdk.json > "$SDK_RELEASE/sdk.json"
node <this-skill>/scripts/ontomato.mjs sdk read components.json > "$SDK_RELEASE/components.json"
node <this-skill>/scripts/ontomato.mjs sdk read node/panel-check.mjs > "$SDK_RELEASE/node/panel-check.mjs"
node <this-skill>/scripts/ontomato.mjs panel type --all > ./type-table.json
```

### Run offline checks (with vs. without a type table)

- **Full offline check (recommended — verifies reads, operations, Actions, and platform/domain component packages against `type-table.json`):**

```sh
node <this-skill>/scripts/ontomato.mjs panel check ./my-app \
  --sdk-dir "$SDK_RELEASE" \
  --type-table ./type-table.json \
  --component-package ./shared/charts \
  --domain-component-package ./local/charts
# or directly via the standalone script (requires --type-table):
node <this-skill>/scripts/panel-check.mjs ./my-app --sdk-dir "$SDK_RELEASE" --type-table ./type-table.json
```

Pass platform component packages with `--component-package <dir>` and domain component packages with `--domain-component-package <dir>` (both repeatable; same-named platform and domain packages coexist and are checked by the same rules). Any platform package, domain package, or domain component not provided offline is listed under `unchecked` with `status: "unchecked"` and **is never treated as passed**.

- **Structure-only offline check (when `--type-table` is omitted):**

```sh
node <this-skill>/scripts/ontomato.mjs panel check ./my-app --sdk-dir "$SDK_RELEASE"
```

  Omitting `--type-table` checks `application.json` (including required `declaration.icon` — list valid icon names with
  `node <this-skill>/scripts/ontomato.mjs sdk icons`), `panel.json` / `projections/*.json` schemas, allowed imports, CSS/UI guardrails, and
  component ports, **but does not verify owner reads, parameters, operations, or customer `Action` IDs against a type
  table**. Check the output's `typeTableChecked` field (or pass `--type-table`) to confirm whether a type table was
  checked.

Use the online `node <this-skill>/scripts/ontomato.mjs panel check ./my-app` when you also need server lookup for
already-registered platform/domain projections or panels.

### Config keys come from the component page

`config` sets only the keys the component publishes on its single page (`docs/components/<ComponentId>.md`, the same
list `components.json` carries): a key the page does not list fails `panel check` with
`config.<key> is not in the author-facing documentation of <componentId>`, and the component would ignore it at
runtime. Platform panels (`panel check --builtin`) are not limited to that list.

### Metric charts and single-member refresh

`MetricChart` is an ordinary projection: `config.chartFile` holds a stored chart file (empty dataset `source`, no embedded
`ontomato.metric` or `ontomato.dataset`) and `data.result` reads the MetricView output
(`{ "source": { "object": { "literal": { "className": "platform:MetricView", "primaryKey": "<metricId>" } } }, "read": "result", "params": { … } }`).
`panel check` checks inline `MetricChart` members against the projection contract: a missing `chartFile`, an embedded
metric reference or a wrong `data.result` read is reported with its member path. Place an already registered chart
projection by its projection ID (`target: { "projectionId": "<id>" }`). To refresh one mounted projection in place, call
`refresh()` on its `<projection>` template ref ([Display components](../RUNTIME.md#display-components)). To change a chart
on a user's personal board, see [Edit a personal board](personal-board-editing.md).
