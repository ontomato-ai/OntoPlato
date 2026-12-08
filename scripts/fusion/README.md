# Fusion scripts

Runtime and acceptance tooling for the DataGov → OntoPlato migration. These scripts run on the isolated test host; they are **transitional** and are deleted or promoted in the P4 cleanup, except the journey acceptance check.

| Script | Purpose |
| --- | --- |
| `serve_readonly_preview.py` | Serves a captured or built workbench UI, optionally proxies the legacy business API on the same origin, and can host the sync UI under the application path (`--sync-ui-prefix`) |
| `serve_sync_read.py` / `sync_read_port.py` | Read-only bridge from the platform to the release engine, over loopback HTTP or a Unix socket; validates platform identity, domain mapping and application admission |
| `check_sync_source.py` | Read-only preflight of an isolated PostgreSQL source (row views, column types, privileges, relation functions) |
| `check_175_journey.cjs` | End-to-end acceptance: application gallery → three-pane workbench → platform-authorized sync page (read-only) → knowledge hand-off |
| `check_gallery_preview.cjs` | Gallery/panel smoke check against a preview origin |
| `register_live_panel.py`, `point_live_panel_agent.py`, `add_live_chat_handoff.py`, `add_live_source_relay.py`, `retire_link_app.py` | One-way migration steps applied to a test deployment; each is idempotent and prints what it changed |
| `r62_resume_*` | Fixture for the interrupted-release drill: 50k rows plus a frozen plan for the resume check |

Requirements: Python 3.11 (no third-party packages for the bridge and preflight), Node 20+ with Playwright/Chromium for the browser checks. Environment-specific values (hosts, credentials, session fixtures) are passed through environment variables or mounted files and are never committed.
