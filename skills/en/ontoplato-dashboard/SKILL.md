---
name: ontoplato-dashboard
description: Headless CLI skill for reading, linking, creating, and updating saved OntoPlato dashboards in unattended or background runs without a live page.
compatibility: Requires Node.js 24+. API commands use ONTOMATO_WORKBENCH_URL with ONTOMATO_TK, ONTOMATO_API_KEY, or ONTOMATO_EXECUTION_CALLBACK.
---

# Dashboard

This skill is for **headless or background runs without a live dashboard page** (for example, scheduled tasks or delegated runs where `present` / `fill_form` / `page_action` are unavailable). When a live `/dashboards` page is open beside a conversation, use the current page context and `ontoplato-page-operator` instead.

Run `node <this-skill>/scripts/dashboard-pages.mjs <command> [options]` from the workspace root (where `<this-skill>` is the directory containing this `SKILL.md`). API commands adapt connections automatically using `ONTOMATO_WORKBENCH_URL` (the workbench base URL before `/api` or the background callback base), user credentials (`ONTOMATO_TK` or `ONTOMATO_API_KEY`) or default-executor callback credentials (`ONTOMATO_EXECUTION_CALLBACK` + `ONTOMATO_RUN_ID`), and optional `ONTOMATO_LANGUAGE`.

| Command | Result |
| --- | --- |
| `link --dashboard-id ID [--card-id ID]` | Print a Markdown link to a saved dashboard or card; selects the card when `--card-id` is supplied. |
| `list` | List the current user's dashboards. |
| `read --dashboard-id ID` | Read the dashboard, groups, and saved card IDs. |
| `card --dashboard-id ID --card-id ID` | Read the saved query, chart drawing, current columns and rows, MetricView description, and truncation metadata. |
| `parameters --dashboard-id ID --card-id ID` | Read parameter fields, current values, readonly keys, and revision. |
| `create --name NAME` | Create an empty dashboard and print `data.id` and `data.name` for subsequent `read`/`link`/`save` calls. |
| `save --operation OP --form work/form.json` | Validate and send the dashboard layout, rename, or parameter update directly to the save API. |

## Dashboard links in replies

Use `list` to find the target dashboard and `read` to obtain card IDs when targeting a card, then call `link` with the saved IDs (never guess IDs from labels). Paste the Markdown `link` printed by `link` directly into your reply with its target intact (you may translate the link label); never build a dashboard address from `ONTOMATO_*_URL`, and never place the link inside a code block.

## Explain a saved card result

Read both `card` and `parameters`, and interpret the result from the returned columns, actual rows, and explicit value formats, preserving nulls and real zeros; an unavailable result is not zero. Distinguish display sorting/limits from MetricView truncation when explaining the visible chart, and describe only the returned scope when truncation is present. Totals, shares, units, and business calculations belong to the MetricView rather than a guessed chart calculation.

The `file.name` returned by `card` refers to the drawing stored inside the saved card, outside this conversation's workspace; never embed, reference, or link to it (including by prefixing `outputs/`). To show a chart, link to the saved card or use `ontoplato-chart` to generate a conversation artifact in the current workspace and reference the path it prints.

## Update a dashboard in headless runs

Write the request body to `work/form.json` and call `save --operation <OP> --form work/form.json`:

| Operation (`OP`) | Save body |
| --- | --- |
| `dashboard.layout` | `{id,groups}`. Keep every desired group and card ID and omit `query`/`source` from all card patches; chart card patches contain `id` and optional `name`/`layout`/`chartFile`. |
| `dashboard.rename` | `{id,name}` |
| `dashboard.chart.rename` | `{id,chartId,resultSetName}` |
| `dashboard.metric.rename` | `{id,metricId,metricName}` |
| `dashboard.group.rename` | `{id,groupId,dimensionName}` |
| `dashboard.card.parameters` | `{dashboardId,cardId,revision,values}`. Pass the parameter form's current `revision` and only edited text values; preserve readonly fields. |

Here `chartId` and `metricId` are saved chart/metric card IDs returned by `read` (not `query.metricId`), and `groupId` is the saved group ID.

## Chart drawing updates

For a drawing change, read the dashboard and the card's current data, then use `ontoplato-chart` to produce the chart file. Before writing the copy into `chartFile: {name,content}` for a headless `dashboard.layout` update, make it storage-ready by clearing metric data rows and removing `ontomato.metric` and `ontomato.dataset`, while keeping all other cards and the existing query. Changes to business meaning or data source belong in the MetricView.
