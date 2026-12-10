# Metric views catalog: common practice

This page is the full-width catalog of this domain's metric views (`platform:MetricView`): search by name and
description, click a row to open its full-width detail page (`/ontology/assets/metrics/detail?selected=<id>`), or click
**New Metric View** to open the detail entry in create mode (`/ontology/assets/metrics/detail?mode=create`).

## Page structure

- `list` reads the owner's unpaged catalog (`list` read, searchable via deep-linked panel state `search`), showing
  the matching total beside the search box and all matching rows with name, description, linked function, origin,
  status, creator, reviewer and last updated time.
- Clicking a row navigates to `/ontology/assets/metrics/detail?selected=<primaryKey>`.
- Clicking **New Metric View** in the page header navigates to `/ontology/assets/metrics/detail?mode=create`.

## Common practice

1. **Look for an existing metric first.** Search `list` via `search` and open candidate rows on
   `/ontology/assets/metrics/detail?selected=<id>` to inspect existing definitions before creating a new metric (apply
   the reuse criteria in `ontoplato-capability-builder`).
2. **Create, edit, or publish a metric.** Open `/ontology/assets/metrics/detail?mode=create` to draft, test, and save a
   new metric view, or open `/ontology/assets/metrics/detail?selected=<id>` to inspect, edit, test, publish (choosing
   its access scope on first publication), or delete an existing metric view.
