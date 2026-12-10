# Flat Named URL Parameters and `deepLink` Rules

## Public state and `deepLink` rules (authoritative rule)

- **What belongs in `manifest.state`**: any state that decides which business view, form, or dialog is shown (`selected`, `tab`, view mode, `search`, `filter`, `sort`, pagination, edit mode, create/grant dialog toggles) must be declared as public panel state so humans and agents share the same view controls via `present`. Purely local ephemeral UI interactions that do not change business content (hover, tooltip expansion, scroll position) stay in private Vue state.
- **What may set `deepLink: true`**: mark **only** state needed to restore the exact same view (`selected`, `tab`, `search`, `filter`, `sort`, view mode) with `deepLink: true`.
- **What must never set `deepLink: true`**: dialog toggles and active-edit trackers (`creating`, `grantDialog`, `dialog`, `compose`, `editingEntryId`) must **never** set `deepLink: true` (keep `deepLink: false`) so shared links never pop open transient dialogs while staying public for agent inspection and control.

## Build flat URLs with `panelAddress`

Take the destination entry's `path` from the `panelUses` in this application's `application.json` (see [Application source](../../../GUIDE.md#application-source)); `panel uses <app-id>` lists only the entries the caller can open. Construct addresses using `panelAddress(path, state)` from `@ontomato/sdk/panel`:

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

Each `deepLink: true` field becomes its own flat query parameter; the encoding for each state type is in [State in an address](../RUNTIME.md#state-in-an-address). `panelAddress` preserves the shell-reserved query parameters (`standalone`, `from`) and `frame.*` parameters; never use them as panel state names.
