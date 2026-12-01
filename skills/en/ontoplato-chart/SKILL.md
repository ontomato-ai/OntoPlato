---
name: ontoplato-chart
description: Build and revise reusable .chart.json charts and maps from query rows or datasets, covering bars, lines, pies, treemaps, funnels, sankey, scatter, heatmaps, radar, sunburst, boxplot, gauge, timeline, graphs, WGS-84 point maps, and China province choropleth maps.
compatibility: Requires Node.js 24 or newer.
---

# OntoPlato Chart

## When to use

Use this skill whenever a conversation needs a reusable chart or map that can also be added to a dashboard, an object view, or a metric widget. It writes a reusable `.chart.json` file; the platform draws it and, when the file names a MetricView, re-reads that MetricView with current parameters. This single skill handles standard ECharts types, WGS-84 point maps (`leaflet-map`), and China province choropleth maps (`admin-choropleth-map`).

## Command

Write the input to a JSON file and run from the workspace root (where `<this-skill>` is the directory this SKILL.md is in):

```sh
node <this-skill>/scripts/index.mjs work/input.json
```

Reference the printed `outputs/<name>.chart.json` path as a Markdown image. The image description is the title shown in the conversation and becomes the card name when added to a dashboard. Keep the title out of the chart file.

The rows must already be at the final grain: counts, shares, and other business calculations belong to the MetricView or retrieval query. This skill selects columns, sorts, and limits for display only.

## Input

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
| `chartType` | yes | Chart or map type from the table below. |
| `name` | yes | Output file name without a directory or extension. |
| `data` | one of | Row objects already in the input file. |
| `dataset` | one of | Data file path in the workspace: an accepted `.dataset.json`, or a JSON array / `{ "rows": [...] }`. |
| `fields` | yes | Roles from the table mapped to real column names. |
| `display` | no | Display settings (`sort`, `displayLimit`, `formats`). |
| `seriesNames` | no | Series column to legend name mapping. |
| `axisNames` | no | `{ "x": "...", "y": "...", "y2": "..." }` axis names. |
| `graphInput` | for `graph` | `object` or `edges`. |
| `featureNameProperty` | optional for choropleth | Boundary property matched by `name`: omit for short names, `fullname` for official full names, `code` for administrative codes. |
| `source` | no | Source reference; only `metric` or `dataset`, and other keys are rejected. |

## Chart types and roles

Roles are literal column names. A value ending in `?` is optional.

| `chartType` | Roles |
| --- | --- |
| `bar`, `line`, `area-line`, `pictorial-bar` | `xAxis`, `yAxis` (one column or several numeric columns) |
| `bar-line` | `xAxis`, `barSeries` (one or more), `lineSeries` |
| `pie`, `donut`, `nightingale-rose`, `treemap`, `funnel` | `name`, `value`, `share?` |
| `sankey` | `source`, `target`, `value` |
| `scatter` | `xAxis`, `yAxis`, `name?`, `size?` |
| `heatmap` | `xAxis`, `yAxis` (both categories), `value` (numeric) |
| `radar` | `name`, `value` (one non-negative axis per row) |
| `sunburst` | `id`, `parent`, `name`, `value`, `share?` (`parent` null on roots) |
| `boxplot` | `category`, `min`, `q1`, `median`, `q3`, `max` |
| `gauge`, `liquid-fill` | `value` (one row, and an explicit format for that column) |
| `timeline` | `date`, `name`, `description` |
| `graph` | with `graphInput: "object"`: `nodes`, `links` (one row holding two JSON arrays); with `graphInput: "edges"`: `source`, `target`, `value?`, `relation?`, `sourceName?`, `targetName?`, `sourceCategory?`, `targetCategory?` |
| `leaflet-map` | `lng`, `lat`, `name`, `value?` (WGS-84 point map) |
| `admin-choropleth-map` | `name`, `value` (China province-level choropleth map) |

## Map rules

### WGS-84 point maps (`leaflet-map`)

- `lng` and `lat` are WGS-84 decimal degrees; convert any other coordinate system before charting.
- The basemap is the platform's bundled `china-provinces` resource. Street-level tiles are not available.
- `name` is the readable place label; `value` scales marker size from 6 to 40px and appears in the tooltip.
- Rows without valid coordinates cannot be placed; fix the data instead of dropping them silently.

### China province choropleth maps (`admin-choropleth-map`)

- Boundaries use the platform's bundled `china-provinces` resource; the skill neither downloads nor caches external boundaries.
- Before writing, every `name` value is verified against the chosen boundary property:
  - default (omit `featureNameProperty`, uses `name`): short province names, such as `北京`, `广东`, `内蒙古`;
  - `fullname`: official full names, such as `北京市`, `广东省`;
  - `code`: administrative codes as text, such as `110000`.
- Any unmatched value is reported and no file is written. Fix the region column or pass the matching `featureNameProperty`.

## Display

`display` accepts `sort`, `displayLimit`, and `formats`. Sorting is stable with nulls last; the underlying values never change.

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

A percent format requires `scale`: `100` maps `0.25` to `25%`, `1` maps `25` to `25%`.

## Source reference

Reading a `dataset` file records that file as the chart's source automatically. When the rows come from one MetricView, also write:

`"source": { "metric": { "metricId": "...", "parameters": { ... } } }`

Copy the ID and parameters from the accepted dataset's metric recipe or from `ontoplato-query` `metrics` / `execute-metric`; never invent them. The MetricView reference wins over the recorded file. Without either a MetricView or a recorded dataset file (for example with inline `data`), the chart can be viewed in this conversation but cannot be added to a dashboard or imported elsewhere. `source` accepts only `metric` or `dataset`; other keys are rejected.

## Revising

Change the input and run the command again with the same `name`. The file is the chart's definition. Reference it as generated and do not edit it by hand. If the command reports `MISSING_FIELDS`, missing regions, or an invalid file, fix the named role or column and rerun.
