---
name: ontoplato-chart
description: Turn data you already have into a chart to see trends, comparisons, composition, distribution, or relationships, or into a map of points or province-level values; switch chart type, sorting, or styling on request and explain the takeaways and scope limits in plain language. Covers single charts or maps only; use ontoplato-analyst or ontoplato-data-retrieval to query and calculate, ontoplato-panel-builder or ontoplato-app-builder to put charts into business pages or team applications, and ontoplato-report for analysis reports or PPTX exports.
compatibility: Requires Node.js 24+; runs locally with no server credentials.
---

# Chart

This skill is the single authoritative `.chart.json` specification across OntoPlato. Use it whenever a user wants to visualize existing data as a chart or map, adjust chart type or display settings, or embed a chart in a report or have it ready for the user to pin to a personal board. Schema validation, source binding persistence, theming, and unified rendering are handled by the bundled script and the platform.

## Scope and Stopping Rules

- **Stop after delivering and explaining the chart**: When the user only asks to draw a chart, switch chart types, sort, or adjust display formatting, produce and show the chart with a concise plain-language explanation and stop—**do not create a board, build a page, or write an analysis report**. When the user wants the chart kept on a personal board, tell them to press **Pin to board** on that chart result and choose one of their standard boards and a group, or a new board tab; the user confirms that save, and you never create or write a board yourself. Hand off to `ontoplato-panel-builder` to embed the chart in a business application page, to `ontoplato-app-builder` to build a whole team application, and to `ontoplato-report` only when the user asks for a report or PPTX.
- **Input rows must already be at final display grain**: Counts, aggregations, shares, and filtering belong to MetricView, `ontoplato-analyst`, or `ontoplato-data-retrieval`. Retrieve or aggregate missing data first rather than calculating or inventing figures inside chart inputs; this skill handles column mapping, sorting, formatting, and display limits only.
- **Choose the chart directly without asking technical questions**: When the user's question and data shape make the chart choice clear, pick a suitable type from the table below and generate it directly—do not ask non-technical users to pick chart type codes, column names, or format parameters. Ask only when there is genuine business ambiguity about what to compare.

## Command and Delivery

The script runs purely locally (bundling the `china-provinces` boundary resource; no network access or server credentials are needed). Write the input JSON and run from the workspace root, where `<this-skill>` is the directory containing this `SKILL.md`:

```sh
node <this-skill>/scripts/index.mjs work/input.json
```

After validating field mappings, display formats, map regions, and row drawability, the script writes `outputs/<name>.chart.json` (overridable via `ONTOMATO_OUTPUT_DIR`) and prints its relative path.

- **Display and title**: Reference the printed relative path as a Markdown image `![Chart title](outputs/<name>.chart.json)` in chat or reports. The image alt text is the title displayed in chat and becomes the card title when pinned to a personal board. **Do not put titles inside the chart file**, invent custom palettes, or hand-edit `.chart.json`.
- **Plain-language explanation and evidence**: Present the key takeaway alongside the chart in plain language, stating scope, units, and the distinction between null and zero values. Distinguish chart display sorting/limits (`sort` / `displayLimit`) from upstream dataset or MetricView truncation, and state only the returned scope when truncated.
- **Revising and troubleshooting**: To change chart type, sorting, limits, axes, or formats, update the input JSON and rerun with the same `name` to overwrite the file. If the script reports `MISSING_FIELDS`, `MISSING_QUARTILE_COLUMNS`, `PERCENT_SCALE_REQUIRED`, unmatched map regions, or validation errors, fix the named role or source data and rerun; these are input problems, not platform limitations.
- **Plain language for the user**: Explain charts with business names and units, without chart type codes, column names, field roles, `.chart.json`, or metric IDs. When the data lacks the business data the chart needs, say what is missing and retrieve it first. When the requested chart or map type is truly absent from the table below and `ontoplato-product-guide` confirms the current version does not support it, first meet the need with the closest chart type and explain the difference, then use `ontoplato-feedback` to draft feedback from this conversation and submit it after the user confirms.

## Input Schema

```json
{
  "chartType": "bar",
  "name": "staff-by-department",
  "dataset": "outputs/staff.dataset.json",
  "fields": { "xAxis": "department", "yAxis": "headcount" },
  "display": { "sort": [{ "field": "headcount", "order": "desc" }], "displayLimit": 10 },
  "source": { "metric": { "metricId": "metric-id", "parameters": { "year": 2025 } } }
}
```

| Field | Required | Meaning |
| --- | --- | --- |
| `chartType` | yes | Chart or map type code from the table below. |
| `name` | yes | Output file name without directory separators or extension. |
| `data` | one of | Inline array of row objects (mutually exclusive with `dataset`). |
| `dataset` | one of | Workspace data file path: an accepted `.dataset.json`, or a JSON row array / `{ "rows": [...] }`. |
| `fields` | yes | Mapping of chart roles from the table below to real column names. |
| `display` | no | Display settings: `sort`, `displayLimit`, `formats`. |
| `seriesNames` | no | Mapping of series column names to legend labels. |
| `axisNames` | no | `{ "x": "...", "y": "...", "y2": "..." }` axis titles. |
| `graphInput` | required for `graph` | `object` or `edges`. |
| `graph` | optional for `graph` | Set `layout` to `force`, `circular` or `none`. Use `directed` for arrows and `showRelationLabels` for edge labels. |
| `featureNameProperty` | optional for choropleth | Boundary property matched by `name` in `admin-choropleth-map`: omit for short names (`name`), `fullname` for official full names, `code` for administrative codes. |
| `source` | no | Single source binding object: accepts only `metric` or `dataset`; any other key or providing both is rejected by the script. |

## Chart Selection and Field Roles

Role values must be real column names in the data; roles ending in `?` are optional. Always use `graph` for new relationship charts (superseding the retired `network-graph`).

| Use for | `chartType` | Field roles |
| --- | --- | --- |
| Category comparison, time trends, area trends | `bar`, `line`, `area-line`, `pictorial-bar` | `xAxis`, `yAxis` (one numeric column or an array of numeric columns) |
| Dual-axis volume and rate comparison | `bar-line` | `xAxis`, `barSeries` (array of one or more numeric columns), `lineSeries` |
| Composition and share | `pie`, `donut`, `nightingale-rose` | `name`, `value`, `share?` |
| Area share / stage conversion funnel | `treemap`, `funnel` | `name`, `value`, `share?` |
| Flows and transfers | `sankey` | `source`, `target`, `value` |
| Two-metric correlation / bubble distribution | `scatter` | `xAxis`, `yAxis`, `name?`, `size?` |
| Two-category matrix intensity | `heatmap` | `xAxis`, `yAxis` (both categories), `value` (numeric) |
| Multi-dimension profile | `radar` | `name`, `value` (one non-negative axis per row) |
| Multi-level hierarchy share | `sunburst` | `id`, `parent`, `name`, `value`, `share?` (`parent` is `null` on roots) |
| Distribution quartiles (five-number summary) | `boxplot` | `category`, `min`, `q1`, `median`, `q3`, `max` |
| Single progress or attainment KPI | `gauge`, `liquid-fill` | `value` (single row, with an explicit format in `display.formats`) |
| Chronological milestones | `timeline` | `date`, `name`, `description` |
| Entity relationship network | `graph` | `graphInput: "object"` uses `nodes`, `links` (one row holding two JSON arrays); `graphInput: "edges"` uses `source`, `target`, `value?`, `relation?`, `sourceName?`, `targetName?`, `sourceCategory?`, `targetCategory?` |
| Coordinate point distribution (WGS-84) | `leaflet-map` | `lng`, `lat`, `name`, `value?` |
| China province value distribution | `admin-choropleth-map` | `name`, `value` |

## Display Settings and Source Binding

### Display settings (`display`)

- `sort`: array of `{ "field": "<column>", "order": "asc" | "desc" }`; stable with nulls last, never mutating underlying values.
- `displayLimit`: positive integer limiting displayed rows only.
- `formats`: maps column names to `{ "kind": "number" | "percent" | "text" | "date" | "currency" }`, with optional `decimals` (non-negative integer) and `currency`. Percent formats (`kind: "percent"`) require an explicit `scale`: `100` displays `0.25` as `25%`, and `1` displays `25` as `25%`.

```json
{
  "sort": [{ "field": "amount", "order": "desc" }],
  "displayLimit": 10,
  "formats": {
    "amount": { "kind": "number", "decimals": 0 },
    "rate": { "kind": "percent", "scale": 100 }
  }
}
```

Themes, palettes, and option safety checks are enforced centrally by the script and platform (PPTX rendering likewise reuses `resources/chart-theme.json` bundled in `ontoplato-report`). Do not pass executable option keys (`formatter`, `renderItem`, `callback`, etc.).

### Single source binding (`source`)

Each `.chart.json` binds at most one formal source, which determines whether the chart can be settled and reused in reports or personal boards:

- **MetricView path**: When rows come from a published MetricView, explicitly write `"source": { "metric": { "metricId": "...", "parameters": { ... } } }`. Strictly only `metricId` and `parameters` are allowed; copy them verbatim from the accepted dataset's metric recipe or `ontoplato-query`, and never invent them or add extra keys such as `revision`.
- **Dataset source.** A delivered `outputs/*.dataset.json` is automatically linked when read. Temporary rows under `work/` produce a preview by default. For reuse on a personal board, link the formal dataset or published metric that actually supplied the data.
- **Preview-only limitation**: Passing inline `data` without `source` limits the chart to the current conversation preview and cannot be pinned to a personal board.

## Map Constraints

- **WGS-84 point maps (`leaflet-map`)**: `lng` and `lat` must be WGS-84 decimal degrees (convert other coordinate systems first). The basemap is fixed to the bundled `china-provinces` resource with no street-level tiles. Providing `value` scales marker size from 6 to 40px and includes it in tooltips. Fix rows missing valid coordinates in the source data rather than silently dropping them.
- **China province choropleth maps (`admin-choropleth-map`)**: Boundaries use the bundled `china-provinces` resource; external boundaries are never downloaded. Before writing, the script checks every row's `name` against the selected boundary property: default (`name`) expects short Chinese province names without administrative suffixes, `fullname` expects official full Chinese province names including administrative suffixes, and `code` expects 6-digit administrative division code strings such as `110000`. Any unmatched region aborts with an error and writes no file; fix the region column or pass the matching `featureNameProperty`.
