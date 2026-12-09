# UI review ledger

## Episteme P0–P2 verification — 2026-12-09

Status: **In progress**, not full functional or visual acceptance.

Workspace typechecking and lint passed (lint retains existing warnings). The workspace test command
passed outside the loopback-restricted sandbox, including 181 web test files and 1030 web tests.
Two additional Evolution component tests verify that connector denial does not hide notifications and
that leaving a dirty source form requires confirmation. Twenty-eight selected Episteme Java tests
passed with JVM agent attachment available, including the real Jackson HTTP boundary, source access,
workflow, history, extraction, and governance checks. Java reactor packaging and production web
packaging passed. Changed governance components pass targeted lint.

These checks do not establish full P0–P2 acceptance. A follow-up outside the sandbox confirmed that
Docker is available; the earlier unavailable result was caused by sandbox access, not a stopped
daemon. Saved credentials for the isolated acceptance domain were located without displaying them.
The repeatable lifecycle acceptance passed against the isolated workbench on loopback port 18090:
draft, publish, immutable versions, concurrent and sequential deduplication, paragraph differences,
keyword/vector/hybrid retrieval, expiry, and offline state. This result covers that deployed runtime;
it does not verify that the latest uncommitted P2 sources have been deployed there.

The complete current-source database/model/API/MCP matrix, populated visual inspection, both themes,
narrow views, keyboard focus and 200% browser zoom remain pending. Earlier acceptance records are
historical evidence, not current-run results.

P2 still lacks creation of actual Definition, Metric View, Workflow and Skill drafts from reviewed
proposals; scheduled Connector sync and collaborative document adapters are also incomplete.
The script-check command stops at eight stale generated/mirrored skill files outside Episteme;
those unrelated files were left unchanged. No full acceptance status is granted by this pass.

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
`sdk-table-page` → `sdk-table-page-body` → `sdk-table-page-slot`. Each page retains its content padding. ObjectList retains standard row heights, a scrolling table viewport, sticky column headings and the footer.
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

Implemented and incrementally deployed on 2026-12-07. The collapsed composer then reserved its target height through
its measured foot, keeping pagination above the floating entry; withdrawn on 2026-12-09, when pages stopped keeping any
room for the floating composer (DESIGN.md "Conversation"). The object table limits technical ID and text widths, renders ID links in secondary monospace text, and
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
| Operations DSL, live logs, test execution, knowledge | Reserved composer space at the bottom of editors, terminals and content (withdrawn on 2026-12-09 with all composer room) |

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

## Episteme application — 2026-12-07

The document library, knowledge search, reader, terms, and object knowledge now share `AppMenu`,
`PlatformPageHeader`, platform gutters, semantic colors, and Element Plus form controls. Application pages
use the left navigation; the reader remains a document detail. Upload, metadata, and term editing use
scrollable dialogs with unsaved-change confirmation. Document filters, localized lifecycle tags, owner
labels, and internal table scrolling replace the former inline upload form and bilingual tab strip.
The reader separates source preview from passages, pending review, and version comparison; selecting a
passage locates its source. Search filters are expandable and scroll independently on short screens.

Acceptance used a local workbench instance (`/#/episteme`): populated document
list, filtered/empty states, upload and term dialogs, unsaved draft dismissal, Chinese search results,
scanned-image source highlighting, text reading, empty review and single-version comparison, and object
selection. Chinese/English switching and light/dark appearance were inspected. At 390px and 640px the
application navigation collapses into a selector; the upload dialog scrolls to the publication controls.
Shared UI and workbench typechecks, targeted lint, production web build, and three workflow tests passed.
The workflow tests cover deep-linked evidence, upload filename metadata, and search-to-source navigation.
Native browser 200% zoom, populated review/version-diff data, and populated object projections were not
part of this visual acceptance; their existing application behavior is retained.

### Episteme table perimeter correction — 2026-12-07

The outer frame already owns the 1px perimeter. Disable Element Plus inner-wrapper bottom pseudo-line
within Episteme tables, matching the existing admin-table convention and preserving cell dividers and
scrollbars. Verified the populated Documents table and empty Terms table on a local workbench instance:
inner bottom line is hidden, outer border remains 1px, and rounded corners are continuous. Production web
build and targeted lint passed; 3 UI workflow, 23 service, and 7 Java governance/boundary tests passed.

### Episteme background tasks and object selection — 2026-12-07

Upload dialogs close after source registration, with a background-task notice instead of waiting for
parsing and extraction. A collapsible task list shows stages, progress, failures, and document links.
Shell notifications persist across workbench navigation and pending task identifiers survive tab reloads.
The Object knowledge form now selects an authorized business class from a dropdown and searches actual
objects by name, identifier, or account. Chinese ontology labels match the existing business dataset.

Live local verification covered background upload, completion notification while viewing Terms,
notification-to-document navigation, business class/object selection, populated related knowledge, and its
source-line link. Four UI regression tests passed, including shell completion notification without
repetition; existing page, source navigation, and upload-metadata checks remain green.

### Episteme review and complete product-resource refresh — 2026-12-07

The local inspection found 24 stale Ontology Manager release files, including the ontology graph
inspector and catalog layouts. The local image overlay had copied only the object-detail panel.
The replacement stages and validates the complete built-in collection and SDK together; all 311
released built-in files and the SDK version were compared with the running container.
The restored graph inspector separates identity from actions and wraps long identifiers correctly.

The graph fullscreen action now uses diagonal expand/collapse arrows. Shared toolbar styles reach
slotted buttons, removing the browser's default border while preserving keyboard focus. When an
embedded browser refuses the native Fullscreen API, the same canvas expands into a viewport overlay;
Escape exits without replacing the graph or losing its selection and layout.

Episteme's task history moves into a header-triggered drawer so it cannot displace the reader or
other page content. The drawer scrolls independently and wraps long filenames. Object, term, and
mention review forms share authorized class/object selectors, and property terms select an actual
class property. Dialog content stays scrollable above fixed actions; document links truncate within
their cells, table frames retain one border, and object controls stack at narrow widths.

Local review covers Documents, Search and filters, Terms and its object/property form, Object
knowledge, reader/passages, empty review/comparison states, metadata and upload dialogs, task drawer,
and the graph inspector. Narrow views were checked at 640px and 390px, including the drawer.
Five focused UI tests passed, including native-fullscreen rejection with canvas identity and Escape
recovery; web/SDK typechecks, web/SDK builds, lint, and complete panel-release checks passed.
This is a layout and interaction review, not a rerun of all P0 data-governance acceptance scenarios.

### Knowledge application naming and graph notices — 2026-12-07

The knowledge application is now named 本体增强知识库 / Ontology-enhanced knowledge base, placed
after Object browser in the business section (sort 45, after Object browser at 40). The application
ID and `/episteme` route remain stable. The sampled object graph no longer renders the lengthy
omitted-relationship status banner; available relationships still draw and actual request failures
retain their error presentation.
