# Configurable Object Views

Read this page when you need to customize the detail layout for an individual ontology object, or combine attributes, linked objects, published MetricViews, and business actions on an object detail page.

In OntoPlato 5.0, object detail rendering is unified on top of **product-layer panels**: when no custom panel is configured, the platform automatically renders a read-only default detail view (attribute summary and linked objects); when customization is needed, create a detail panel via **App builder** (`/app-builder`) or `ontoplato-panel-builder` (or copy / derive from a template in panel details) and bind it to the target object type.

## Open object details

- **Entry points**: double-click a row with a detail link in **Object browser** (`/browser/data`) table view, or click a node in the instance graph and jump to full details, to open the full-page object detail view; the detail drawer in Personal workspace reuses the same object detail content panel.
- **Runtime route**: `/browser/views?selected=<className>~<primaryKey>` (with optional `returnTo=workspace` to return to the workspace). The header provides Back, Favorite star, Refresh, and (for authorized administrators) **Configure presentation**.
- **Legacy link compatibility**: old URLs `/views/<encoded-class-name>?key=<encoded-primary-key>` and `/browser/views/<encoded-class-name>?key=<encoded-primary-key>` automatically redirect to `/browser/views?selected=<className>~<primaryKey>`; old editor links `/ontology/objects/<encoded-class-name>/view` redirect to `/ontology/objects?selected=<className>`.
- **Vector document attributes**: vector attributes in object details are displayed as file entries, supporting opening excerpts, opening in a new tab, or downloading under the original filename.

## Configure and replace object detail panels

Administrators with object presentation configuration permission (`object-details.mapping.change`) can bind a custom detail panel to a business object type:

1. **Prepare a detail panel**: create a detail panel that accepts the current object reference `selected` (`{ className, primaryKey }`) via **App builder** (`/app-builder`) or `skills/en/ontoplato-panel-builder/SKILL.md` in this repository (or copy / create from a template and maintain it in **Ontology manager → Products → Panels**).
2. **Bind to the object type**: click **Configure presentation** in **Object browser** (`/browser/data`) table mode or on any detail page (`/browser/views`) of that class, select the target detail panel, and save.
3. **Restore the default view**: click clear binding in the same dialog to restore the platform's built-in read-only default detail view (`ObjectSummary` attribute summary + `ObjectRelations` linked objects, where clicking a linked object switches the current object in place).

> Panels store only their current definition (with version numbers preventing concurrent overwrites). Panel edits take effect on the next open without managing separate publish snapshots; permissions and usage relationships are likewise enforced server-side.

## Embed charts in object views and product pages

When displaying charts, distinguish between **product-layer panels** and **legacy object projection views**:

- **Product-layer panels (recommended)**: when registering a `MetricChart` projection in a panel, you can point `sourceCard` at a chart card on a dashboard—the projection then stores a **source card reference** and reads that dashboard card's current visualization spec at runtime (so later edits to the source dashboard card sync automatically to the panel); alternatively, omit `sourceCard` and bind data and configuration directly to the component.
- **Legacy object projection views**: when **importing** a chart from a personal dashboard into a legacy object projection document, it saves a copy of the `.chart.json` spec at that time (with no row snapshot or embedded source) plus a single published **MetricView** reference, binding parameters via `ViewBinding` to fixed values, current object fields, primary key/class name, or page variables; later edits to the source dashboard do not alter that copy.

In both paths, the corresponding view/panel runtime fetches metric output data under the current user's permissions and passes it to the unified platform chart component (`MetricChart` from `@ontomato/foundation-ui/chart`) without invoking skills on the page. If the metric output lacks a column required by the chart file or fails chart-file validation, the UI displays the error reason directly without drawing a chart. When results are truncated or incomplete, the two paths behave differently: legacy object projection views reject incomplete results at read time and show an error instead of drawing; paths that pass both result rows and truncation metadata to the chart component display a truncation notice alongside the chart (or an empty state when there are zero rows).

## Permission and error boundaries

- **Strict permission enforcement**: object attributes, linked objects, published MetricViews, and business actions all enforce server-side data permissions and entry/object `USE` grants.
- **No silent fallback**: when an object type is bound to a custom detail panel that is unavailable or inaccessible to the current user, the detail area displays an unavailable or permission-denied message in place instead of silently falling back to a generic property list.
- **Legacy object projection schema**: `packages/contracts/src/object-views.ts` retains the legacy object projection contract schema; for object detail pages, use product-layer panels (`builtin-product-object-detail` / `builtin-product-object-detail-body`) and the **Configure presentation** mechanism directly.
