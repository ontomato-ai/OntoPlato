# Flat Named URL Parameters and `deepLink` Rules

## Public state and `deepLink` rules (authoritative rule)

- **What belongs in `manifest.state`**: any state that decides which business view, form, or dialog is shown (`selected`, `tab`, view mode, `search`, `filter`, `sort`, pagination, edit mode, create/grant dialog toggles) must be declared as public panel state so humans and agents share the same view controls via `present`. Purely local ephemeral UI interactions that do not change business content (hover, tooltip expansion, scroll position) stay in private Vue state.
- **What may set `deepLink: true`**: mark **only** state needed to restore the exact same view (`selected`, `tab`, `search`, `filter`, `sort`, view mode) with `deepLink: true`.
- **What must never set `deepLink: true`**: dialog toggles and active-edit trackers (`creating`, `grantDialog`, `dialog`, `compose`, `editingEntryId`) must **never** set `deepLink: true` (keep `deepLink: false`) so shared links never pop open transient dialogs while staying public for agent inspection and control.

## Build flat URLs with `panelAddress`

Confirm the destination entry's registered `path` with `node <this-skill>/scripts/ontomato.mjs panel uses <app-id>`, then construct addresses using `panelAddress(path, state)` from `@ontomato/sdk/panel`:

```js
import { panelAddress, usePanelContext } from "@ontomato/sdk/panel";

const { navigate } = usePanelContext();
// Fixed single-type object state -> "/ontology/relations/detail?selected=belongs_to"
await navigate(panelAddress("/ontology/relations/detail", { selected: ref.primaryKey }));
// Multi-type object-union state -> "/ontology/map?selected=platform:ObjectType~Student&tab=relations"
await navigate(panelAddress("/ontology/map", {
  selected: { className: "platform:ObjectType", primaryKey: "Student" },
  tab: "relations",
}));
```

| State type / scope | Flat query encoding | Example |
| --- | --- | --- |
| Scalar (`string`, `number`, `boolean`) | `<name>=<value>` (omitted when empty or default) | `?tab=entries&sort=updated` |
| Single-type `object` | `<name>=<primaryKey>` | `?selected=my-app` |
| Multi-type `object-union` | `<name>=<className>~<primaryKey>` | `?selected=platform:ObjectType~Student` |
| `child-object` | `<name>=<parentPk>~<childPk>` (or `<parentType>~<parentPk>~<childPk>`) | `?field=Student~name` |
| `list` | Repeated `<name>` parameters | `?tag=a&tag=b` |
| Application frame `deepLink` field | `frame.<name>=<value>` | `?frame.term=2026-fall` |

Shell-reserved query parameters (`standalone`, `from`) and `frame.*` parameters are preserved automatically by `panelAddress`; never use them as panel state names. See [State in an address](../RUNTIME.md#state-in-an-address) and the [object reference shapes table](../RUNTIME.md#object-reference-shapes-quick-reference).
