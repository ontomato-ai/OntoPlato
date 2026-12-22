---
name: ontoplato-dashboard
description: "Manage OntoPlato dashboards and cards: inspect and link existing dashboards, explain saved card data, create dashboards, add persisted chart or dataset artifacts as cards, and update groups, names, layout, chart drawings, and query parameters. Use ontoplato-chart for a standalone chart, ontoplato-report for analysis reports, and ontoplato-page-operator for live unsaved page drafts or confirmation-gated page deletions."
compatibility: Requires Node.js 24+. API commands accept platform environment variables (ONTOMATO_WORKBENCH_URL with ONTOMATO_TK, ONTOMATO_API_KEY, or ONTOMATO_EXECUTION_CALLBACK) or application.yml in the working directory or skill directory.
---

# Dashboard

Use this skill to inspect, link, explain, create, and update a user's saved OntoPlato dashboards and cards.

## Scope, Direct Execution, and Boundaries

- **Act directly when the request is clear and authorized**: Platform conversations, scheduled/background runs, and external CLIs can all run this skill's formal CLI commands directly and verify the result—do not open `/dashboards`, fill a form for manual submission, or ask redundant confirmation just for ceremony. Having no live page open is never a reason to refuse.
- **When to use or pair with `ontoplato-page-operator`**: Use `ontoplato-page-operator` only when the user is working on an open `/dashboards` page and needs to inspect or adjust unsaved draft previews on screen, open and focus a dashboard or card in the side panel via `present`, or run a live-page-only operation not exposed by this CLI (such as deleting an entire dashboard through the platform confirmation dialog).
- **Stop at what the user asked for**: Keep read/explanation requests strictly read-only. For renames, layout edits, chart style updates, or parameter changes, touch only the requested items and preserve all other groups and cards. Stop writing on permission errors, missing targets, or missing required platform artifact IDs; report what step was not completed without fabricating IDs or bypassing access controls.
- **Neighboring skills**: Use `ontoplato-chart` for standalone conversation charts, `ontoplato-report` for analysis reports or PPTX exports, and MetricView authoring for changes to business definitions or data sources (never guess or override them on a dashboard card).

## Command Entrypoint and Connection

Run `node <this-skill>/scripts/dashboard-pages.mjs <command> [options]` from the workspace root (where `<this-skill>` is the directory containing this `SKILL.md`). The shared connection layer adapts authentication automatically: platform-injected `ONTOMATO_WORKBENCH_URL` with `ONTOMATO_EXECUTION_CALLBACK` + `ONTOMATO_RUN_ID`, `ONTOMATO_API_KEY`, or `ONTOMATO_TK`; outside the platform when env vars are unset, it reads `application.yml` in the working directory or skill directory (`envUrl`/`workbenchUrl` with `apiKey`, `tk`, or `user` + `password` + `domainId` via SSO). Never ask the user for credentials or print secrets.

| Command | Purpose |
| --- | --- |
| `list` | List the current user's dashboards. |
| `read --dashboard-id ID` | Read the dashboard, groups, and saved card IDs. |
| `link --dashboard-id ID [--card-id ID]` | Generate a relative Markdown link to a saved dashboard or card (chart, metric, or table card). |
| `card --dashboard-id ID --card-id ID` | Read the saved query, chart drawing, current columns and rows, MetricView description, and truncation metadata. |
| `parameters --dashboard-id ID --card-id ID` | Read card parameter fields, current values, readonly keys, and `revision`. |
| `create --name NAME` | Create an empty dashboard (`groups: []`) and print `data.id` and `data.name`. |
| `create-group --dashboard-id ID --name NAME` | Add an empty group to an existing dashboard. The server assigns its ID. |
| `restyle-chart --dashboard-id ID --card-id ID --chart-file outputs/new.chart.json` | Replace one saved chart drawing while retaining its query and all other cards. |
| `add-chart-file (--form work/card.json \| --artifact-id UUID [--session-id UUID] [--run-id UUID] (--dashboard-id ID --group-id ID \| --name NAME) [--title TEXT])` | Add a platform-persisted `.chart.json` artifact to an existing group, or create a new dashboard with that first chart card in one step. |
| `add-dataset (--form work/card.json \| --dataset-artifact-id UUID --dashboard-id ID --group-id ID [--session-id UUID] [--name TEXT])` | Settle a formal `.dataset.json` artifact from a platform conversation into a table card in an existing group. |
| `create-from-dataset (--form work/card.json \| --dataset-artifact-id UUID [--session-id UUID] [--name TEXT])` | Create a new dashboard and its first table card directly from a formal `.dataset.json` artifact in a platform conversation. |
| `save --operation OP --form <work/form.json\|@file\|json>` | Validate and submit dashboard layout, group, rename, or card parameter updates. |

## Creating Dashboards and Adding Cards

Use `dashboard.layout` for groups and saved cards. Choose a command by source when adding a new card.

- **Create a dashboard with its first card in one step (recommended)**:
  - Chart card: `add-chart-file --artifact-id <uuid> [--session-id <uuid> --run-id <uuid>] --name "Dashboard Name" [--title "Card Title"]` (creates a group and card automatically);
  - Table card: `create-from-dataset --dataset-artifact-id <uuid> [--session-id <uuid>] [--name "Dashboard Name"]`.
- **Adding a card.** Reuse an existing target group. If `groups: []`, run `create-group --dashboard-id ID --name "Group name"` and use `read` to get the saved group ID for `add-chart-file` or `add-dataset`.
- **Platform artifact ID boundaries**:
  - `add-chart-file` works both inside and outside the platform. Inside a platform run, omitting `--session-id` / `--run-id` defaults to `ONTOMATO_SESSION_ID` / `ONTOMATO_RUN_ID`. Outside the platform, you must supply `{sessionId, runId, artifactId}` of an existing `.chart.json` artifact persisted in a platform conversation owned by the caller. The API validates ownership and chart schema and does not upload standalone local `.chart.json` files.
  - `add-dataset` and `create-from-dataset` depend on a formal settleable `.dataset.json` artifact (`sessionId` + `datasetArtifactId`) from a platform conversation and do not upload standalone local dataset files.
  - If the current context does not have the required artifact UUID, state honestly that the card cannot be added directly via CLI (never fabricate UUIDs); the user can add it from the conversation card action instead.

## Linking Dashboards and Explaining Saved Cards

- **Link to the saved card.** Use the `link` returned by `restyle-chart`. For other tasks, generate it with the `link` command as needed. In the platform, keep the entire `#/dashboards?...` destination verbatim. Translate only the label. Never prefix it with a host or placeholder. External callers supply their actual platform URL to open it in a browser.
- **Explain card results**: Read both `card` and `parameters`, and base your explanation on the returned columns, actual rows, explicit formats, active parameters, and truncation metadata. Preserve nulls and real zeros (unavailable is not zero); distinguish chart display sorting/limits from MetricView truncation, describing only the returned scope when truncated; totals, shares, units, and business calculations belong to the MetricView rather than chart-based estimates.
- **Do not reference internal card drawing paths**: The `file.name` returned by `card` refers to the drawing stored inside the saved card, outside this conversation's workspace; never embed, reference, or prefix it with `outputs/`. To show a chart, link to the saved card or generate a conversation chart with `ontoplato-chart` and reference its printed path.

## Updating Layout, Names, Parameters, and Chart Drawings

Write the request body to `work/form.json` (or pass inline JSON) and run `save --operation <OP> --form work/form.json`:

| Operation (`OP`) | Request body |
| --- | --- |
| `dashboard.layout` | `{id, groups}`. Keep every group and card ID you intend to retain, and omit `query`/`source` from card patches; chart card patches take `id` plus optional `name`/`layout`/`chartFile`, and metric/table card patches take `id` plus optional presentation fields (rename a table card via `{id, name}` in `tables`). |
| `dashboard.rename` | `{id, name}` |
| `dashboard.chart.rename` | `{id, chartId, resultSetName}` |
| `dashboard.metric.rename` | `{id, metricId, metricName}` |
| `dashboard.group.rename` | `{id, groupId, dimensionName}` |
| `dashboard.card.parameters` | `{dashboardId, cardId, revision, values}`. Read `parameters` first for the current `revision` and editable keys; pass only edited text values and preserve readonly fields. |

Here `chartId` and `metricId` are saved card IDs returned by `read` (not `query.metricId`), and `groupId` is the saved group ID.

**Restyling one chart.** Use `card` for current data, generate the drawing with `ontoplato-chart`, then call `restyle-chart`. The command reads the layout, extracts the presentation from a copy of the chart and keeps the saved query and all cards. The new snapshot and source stay out of storage.

## Verification and Reporting

Treat a successful command receipt as confirmation, re-reading with `read` or `card` when needed; stop subsequent writes on validation or server errors. Report to the user in plain language which dashboard and card were inspected or changed, what took effect, any truncation or incomplete step, and include the generated `link`. Omit API endpoints, internal operation names, and raw UUIDs unless the user asks.
