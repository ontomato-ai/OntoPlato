# Metric views catalog: common practice

This page is the full-width catalog of this domain's metric views (`platform:MetricView`): search by name and
description, and click a row to open its full-width detail page (`/ontology/assets/metrics/detail?selected=<id>`).

## Page structure

- `list` reads the owner's unpaged catalog (`list` read, searchable via deep-linked panel state `search`), showing
  the matching total beside the search box and all matching rows with name, description, linked function, origin,
  status, creator, reviewer and last updated time.
- Clicking a row navigates to `/ontology/assets/metrics/detail?selected=<primaryKey>`.
- This catalog does not expose a manual creation button or blank creation form; new metric views are created through
  the platform capability skills or owner APIs.

## Common practice

1. **Look for an existing metric first.** Search `list` via `search` and open candidate rows on
   `/ontology/assets/metrics/detail?selected=<id>` to inspect existing definitions (apply the reuse criteria in
   `ontoplato-capability-builder`).
2. **Inspect, edit, test, publish, or delete an existing metric.** Open
   `/ontology/assets/metrics/detail?selected=<id>` to inspect, edit, test, publish (choosing its access scope on first
   publication), or delete an existing metric view.
