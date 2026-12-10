# Applications catalogue — agent recipes

This page lists platform and domain applications (`platform:Application`) at `/ontology/applications`.

## Public states

- `search`: keyword filter for the application catalogue.
- `scope`: `"visible"` (all authorized), `"mine"`, `"shared"`, or `"maintainable"`.
- `sort`: `"id"` (default product order), `"name"`, or `"updated"`.
- `copySource`: `platform:Application` reference that opens the centered copy-application dialog (`copyForm`; public state only, not written to the URL).

## Common flows

1. **Inspect or maintain an application**:
   - Click a row or navigate to `/ontology/applications/detail?selected=<app-id>`.
   - Identity editing (including `allowStandalone`), runtime summary (including copyable `externalLink`), entry maintenance, panels & projections inspection, grants & sharing, and deletion all live on `/ontology/applications/detail`.
2. **Create a new application**:
   - This catalog does not host a manual blank-application form. Click **Go to App Builder** in the header (or navigate to `/app-builder`) to build and register a new application.
3. **Copy an existing domain application**:
   - Set `copySource` via `present` (or use the row **Copy** action) to open the centered copy dialog backed by `copyForm`, then edit fields via `fill_form` and save via `page_action` when requested.
