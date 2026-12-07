# UI review ledger

This ledger records page-by-page implementation and acceptance against [DESIGN.md](DESIGN.md).
An implemented change is not full page acceptance. Pages not listed have not been reviewed in this pass.

## Personal workspace — `/home`

Status: **In progress**. First control-consistency pass implemented on 2026-12-07.

### Ownership and inspection

- Page composition, preferences, and detail drawer headers: `packages/platform-shell/resources/builtin-panels/personal-workspace/panel.html`.
- Layout and opening-mode state: the adjacent `panel.mjs` and `panel.json`; persistence remains unchanged.
- Conversation entry: `packages/apps-sdk/src/base/ConversationEntry.vue`.
- Shared control treatment: Element Plus and `packages/design-tokens/src/components.css`; no foundation or palette changes.
- Live inspection covered the greeting/composer, quick links, empty application/dashboard/object sections, populated recent conversations and visits, task empty state, and preferences drawer.

### Implemented

- Conversation entry uses the shared button primitive for its normal, primary, disabled, hover, and focus treatment.
- Preference footer actions use the same minimum height and equal available widths, wrapping into full-width rows on narrow screens.
- Presets use the same SDK button primitive and neutral hover treatment as both footer actions; selected presets retain their distinct selection state. Opening-mode controls use the existing control/spacing tokens and expose their names and selected state.
- Drawer close buttons use a shared square target with zero native padding and centered icon alignment. Verified the live icon center matches the 28 × 28px target center on both axes.
- Custom header links, presets, and opening-mode buttons have visible keyboard focus. Disabled refresh no longer gains an enabled hover treatment.
- The preferences drawer is capped at the viewport width. Its rows stack in narrow containers; detail drawer headings and actions can wrap.

### Verification

- Reproduced the deployed footer discrepancy: approximately 32.2px versus 28px high.
- An isolated source-component fixture measured both corrected actions at 175 × 32px in the standard drawer and 278 × 32px when stacked at a 320px viewport.
- Visually inspected Chinese/light, English/light, and English/dark preference layouts, including desktop viewports of 1440 × 900 and 1280 × 720 and a narrow viewport of 320 × 640. Checked keyboard focus traversal and opening-mode selected semantics in the fixture.
- SDK typecheck and changed-component lint passed. Both existing conversation-entry integration suites passed (four tests); the shipped built-in panel source validation passed.
- The fixture used the actual preference template, shared button, and conversation entry with sample state. It did not exercise server persistence, authorization, or real detail data. No private live-page screenshots are committed.

### Remaining acceptance

- The local Docker workbench was incrementally updated on 2026-12-07 with compiled web/SDK assets and the matching personal-workspace panel bundle. The service passed its health check; the live preferences drawer rendered both footer buttons at 171 × 36px under its active density. This update is in the existing container layer, not a newly completed release image; recreating that container requires reapplying or building these assets.
- Verify populated applications, tasks, dashboards/cards, and objects and their detail drawers with suitable test data, including long titles and narrow layouts.
- Verify loading, error, restricted-permission states, persisted layout changes, and real 200% browser zoom.
- Check the shared conversation-entry change on its other consuming pages as those pages enter review.

## Standalone table catalogs

Status: **Implemented** on 2026-12-07; basic live layout checks completed, full page acceptance remains separate.

The shared sizing chain is owned by `packages/apps-sdk/src/panel/panel-member.css`:
`sdk-table-page` → `sdk-table-page-body` → `sdk-table-page-slot`. Each page retains its content padding and composer
clearance. ObjectList retains standard row heights, a scrolling table viewport, sticky column headings and the footer.
No implicit rule is applied to all tables. Existing duplicate page/slot sizing declarations were removed.

| Owner | Updated catalogs |
| --- | --- |
| Permissions | Members, Roles, Permission policies |
| Settings | Audit log, External MCP services |
| Ontology Manager | Object types, Attributes, Relationship types, Functions, Actions, Workflows, Applications, Projections, Agents, Metric views, Panels, SDK components |

Object types opt in only for the catalog, not object details. Projections opt in only while showing the catalog,
not its create form. Role-detail related tables remain content-sized.

Verification: production web build; shipped panel validation; 71 existing tests across nine suites covering roles,
policies, table paging, functions, workflows, attributes, object types, projections and agent candidates. Live Docker
inspection covered all 14 catalogs, short and empty results, member search/clear, and a role-detail member table.
At 1280 × 720, a populated application list scrolled inside a 400px viewport while the column header stayed at its top
and pagination stayed above the composer. Members remained usable at widths of 760px and 640px.

The local Docker update is incremental (web assets, SDK bundle, and panel templates); recreating its container
requires reapplying the build. No user records or permissions were changed for this review.

Remaining: full theme/zoom/permission/error-state acceptance and populated detail states. Mixed-content pages retain their own layouts. The panel catalog keeps unavailable panels in a separately scrollable region; SDK component details keep content-sized reference tables.

## Object browser — table row hover

Implemented on 2026-12-07 in `packages/apps-sdk/src/base/ObjectList.vue`.
Non-activatable rows keep the neutral row hover used by the rest of the table; their cursor remains default and
only the object link remains clickable. Fixed left and right cells composite translucent hover/selection fills over
an opaque surface, preventing horizontally scrolled text from showing through. Verified the deployed table at
1280 × 720 with horizontal scrolling, ordinary-cell hover and pointer exit. Web build and 49 existing ObjectList,
paging and data-browser tests passed. Full dark-theme and semantic row-tone acceptance remain for a later pass.

### Object browser high-priority presentation pass

Implemented and incrementally deployed on 2026-12-07. The collapsed composer now reserves its target height through
its measured foot, keeping pagination above the floating entry; expanded and collapsed states retain the same dock
contract. The object table limits technical ID and text widths, renders ID links in secondary monospace text, and
provides full cell text on hover for dynamic columns. Configuration, filtering, column settings and export share the
compact toolbar height and neutral outlined treatment. Live checks confirmed 28px toolbar buttons, approximately
197px ID-column width, full department text in the cell title, and a 60px measured collapsed foot. The frontend and
SDK builds passed, along with 12 data-browser/dynamic-column tests and four composer-drag tests. Lint reported only
pre-existing unused symbols in ObjectList. No fields or actions were removed.


## Cross-page high-priority pass — 2026-12-07

This pass checks the available local data and initial/empty states; it does not certify every business workflow.

| Pages | Observed state and outcome |
| --- | --- |
| Application gallery, dashboards, schedules | Cards or empty catalogs and create dialogs inspected; no additional blocking layout issue confirmed |
| Agent platform, agent editor, application builder | Initial/editor layouts inspected, including the agent editor at narrow width; no records saved |
| General settings, model usage, model providers, adapters, published MCP | Available settings and bottom-of-form scrolling inspected; no configuration changed |
| System monitor | Loaded resource cards inspected |
| Organization, business knowledge | Empty split layouts inspected |
| Ontology graph, visual modeling, capability map | Available graph/layout states inspected; graph interactions and every zoom level remain outside acceptance |
| Panels and SDK components | Full-height catalogs and internal scrolling verified; component details remain content-sized |
| Metric views, actions, user feedback | Explicit localized column labels prevent raw schema keys in empty tables |
| Operations diagnosis, turn evidence, results, test cases | Initial/empty compositions inspected |
| Operations DSL, live logs, test execution, knowledge | Reserve composer space so the bottom of editors, terminals and content stays reachable |

The final local Docker web/SDK assets and changed panel resources were refreshed for inspection. Live checks covered
catalog scrolling, settings form endings, translated empty-table headings, and DSL/log panes above the composer.
No production data, credentials, permissions, or external integrations were edited during visual review.

Validation: lint completed with warnings and no errors; workspace typecheck, production web and SDK builds passed.
The frontend suite passed all 999 tests. Workspace suites were completed in segments after restoring dependencies,
allowing loopback listeners and fetching the full Git history required by the locale ratchet; the previously blocked
workbench UI suite passed all 201 tests. Shipped-panel validation passed. Script checks passed apart from three
checks that scanned ignored local deployment files; all four deployment hygiene tests passed against a tracked-source
snapshot. Obsolete source-text assertions that required a zero-height folded composer were removed; the existing
composer behavior tests remain in place.

Remaining deeper acceptance: populated dashboard/task/application details, every error/loading/permission combination,
all dark-theme variants and real 200% browser zoom. These are not claimed as completed by this high-priority pass.
