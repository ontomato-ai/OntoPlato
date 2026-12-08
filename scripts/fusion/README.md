# Fusion scripts

Runtime and acceptance tooling for the DataGov → OntoPlato migration. These scripts run on the isolated test host; they are **transitional** and are deleted or promoted in the P4 cleanup, except the journey acceptance check.

| Script | Purpose |
| --- | --- |
| `serve_readonly_preview.py` | Serves a captured or built workbench UI, proxies the legacy business API on the same origin, hosts the sync UI under the application path (`--sync-ui-prefix`), and — while pages still need the legacy backend — signs in once with `DATAGOV_PREVIEW_USER` / `DATAGOV_PREVIEW_PASSWORD` so a platform user can open the frame. Unset those to disable it |
| `serve_sync_read.py` / `sync_read_port.py` | Read-only bridge from the platform to the release engine, over loopback HTTP or a Unix socket; validates platform identity, domain mapping and application admission |
| `check_sync_source.py` | Read-only preflight of an isolated PostgreSQL source (row views, column types, privileges, relation functions) |
| `check_175_journey.cjs` | End-to-end acceptance: application gallery → three-pane module → platform connection catalogue → sync page (read-only, no tab strip) → knowledge hand-off |
| `check_gallery_preview.cjs` | Gallery/panel smoke check against a preview origin |
| `retire_link_app.py` | One-way, idempotent retirement of the duplicate global governance link application; backs the row up before deleting it |
| `r62_resume_*` | Fixture for the interrupted-release drill: 50k rows plus a frozen plan for the resume check |

## Panel registration

The panel source lives in `applications/data-governance/panels/datagov-workbench/`. Its `panel.html` keeps the placeholder `__DATAGOV_WORKBENCH_URL__`; registration must substitute the deployment address, otherwise the frame loads an invalid address and the panel stays in the loading state. Register from that source rather than patching a deployed panel through the database: stacked patches previously nested a handler inside another branch and silently broke a relay.

## Requirements

Python 3.11 (no third-party packages for the bridge and preflight), Node 20+ with Playwright/Chromium for the browser checks. Environment-specific values (hosts, credentials, session fixtures) are passed through environment variables or mounted files and are never committed.
