# Author an OntoPlato Panel

1. **Discover available reads and operations before writing code.** Run `node <this-skill>/scripts/ontomato.mjs panel type <type-id>` (and `--read <name>` for one read's parameters and `resultSchema`):
   - **Customer ontology classes** (such as `Student`, `Order`): projections bind only read or write functions (`bindsElement` marks applicable types only; binding a class alone is rejected). Bind generic reads (`query`, `record`, `form`, `createForm`), MetricViews, and Actions (object-targeted and top-level targetless Actions via `panel type --all`).
   - **Platform types** (`platform:*`, such as `platform:Relationship`, `platform:Application`): bind built-in platform reads and management operations.
2. **Respect boundaries and authoring rules:**
   - **Hierarchy**: platform sidebar → default app menu or frame panel → current entry panel → nested panels, projections, and data-free SDK UI primitives.
   - **Component selection and reuse order**: follow the [component and asset reuse order](recipes/component-vs-panel-responsibility.md#component-and-asset-reuse-order-authoritative-rule) and [Controls & guardrails](recipes/controls-and-guardrails.md#override-official-component-appearance-with-panel-css).
   - **Write a member's values in one place**: fixed configuration belongs in member `config`, and page-driven values belong in `:values` at placement. `:inputs` carries only catalogue-listed input ports and renders as an isolated instance (without sharing panel-level form drafts or outputs). Duplicating a key in both places fails offline checks (keep `:values` and remove the fixed copy from `config`). See [FIELDS.md](FIELDS.md#where-a-members-value-is-written).
   - **Logic belongs to capabilities; layout and wiring belong to panels**: keep calculations and judgments in MetricViews, Actions, or platform built-in reads; panels coordinate layout (`@container`/flex/grid), typed public state, visibility, flat navigation (`panelAddress`), and read-only outputs (`usePanelOutput`/`usePanelOutputs`).
3. **Pick a matching [page template](../templates/README.md)** (also read [Migrating an existing page](../migrate-existing-page.md) when migrating an existing page):
   - Place `<page-header>` at the top when needed and wire edit Save/Discard through `usePanelFormDraft("form")`; use `<sdk-button>` for local UI actions and `OperationButton` / declared member operations for business writes.
   - Use `<sdk-*>` UI primitives, `v-sdk-*` directives, `--sdk-*` theme tokens, and `usePanelContext().notify()`; never use `el-*`, `--el-*`, `v-loading`, `element-plus`, or direct `fetch`/`XMLHttpRequest`.
   - Unmount closed or unavailable forms/actions with `v-if`; keep same-object tabs and off-screen lists mounted with `v-show`; confirm before leaving dirty edits.
   - Follow the [public state and `deepLink` rules](recipes/url-parameters.md#public-state-and-deeplink-rules-authoritative-rule).
4. **Check, preview, and publish.** Run `panel check` on the application root, review the candidate commit in Application Builder, follow [Check, preview, and publish](../../GUIDE.md#check-preview-and-publish), and verify the published entry at both full-page and beside-conversation widths; see [Troubleshooting](recipes/troubleshooting.md) if anything looks off.

Keep each owned panel under `panels/<panelId>/` (`panel.json` holds manifest and metadata; members reference projections by ID), owned projections under `projections/<projectionId>.json`, and uses/metadata in root `application.json` (see [Application source](../../GUIDE.md#application-source) and [two-entry template](../templates/two-entry-catalog-detail/README.md)). Hand off the published entry's site-relative path; set `"allowStandalone": true` in `application.json` to allow external `standalone=1` links.

## Check the assistant from the page

Humans and agents share the exact same form, button, API, and permissions. Open the published entry beside a conversation, select a test record, choose an assistant in the page composer, and verify:

1. **Observe & read**: "What page, tab, and record are open? Read [field] on this record."
2. **Navigate & update state**: "Switch to [another record / tab / open the create dialog]." Verify the panel updates in place without reloading or writing.
3. **Fill form directly**: "Change [field] to [value] without saving yet." Verify `fill_form` edits the live form directly and leaves it unsaved, and that same-page `present` returns `blocked_unsaved` if it would switch targets or unmount the dirty form.
4. **Save / execute**: "Save this form / Run [declared operation] on this record." Verify confirmation by default (invalidated if the human edits while waiting) and automatic list/metric refresh after success.

For read-only pages, verify observation, navigation, and state switching. See [SKILL.md](../../SKILL.md#what-you-want-to-do--where-to-look) for task-indexed recipes and [FIELDS.md](FIELDS.md) / [RUNTIME.md](RUNTIME.md) for generated contracts.
