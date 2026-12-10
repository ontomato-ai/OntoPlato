# Metric view detail: common practice

This page is the full-width detail and edit entry for one existing metric view (`platform:MetricView`) at
`/ontology/assets/metrics/detail`: inspect or edit a metric view's definition, query package, column labels, logic and
parameter bindings, run live draft tests against real data, save or discard changes in the page header, or delete the
metric. There is no manual creation mode on this page.

## Page structure

- Deep-linked state `selected` (`platform:MetricView`) opens an existing metric view; opening without `selected` renders
  the missing-item empty state.
- Single-row `<page-header>` carries the back link to `/ontology/assets/metrics`, the metric's title (`header` /
  `ObjectHeader` with `:fallback-title`), the **Test** button, the owner delete action (`remove` / `metricViews.delete`,
  hidden when unavailable), and the header **Save** / **Discard** controls wired to `definition`.
- `definition` (`ObjectForm`, `form` read, saved via `definition.save` / `platform:MetricView.save`) mounts only once
  the selected metric record is ready; `loading`, `awaiting`, `forbidden`, `error`, and `missing` states render in place
  without mounting the form.
- `testMarkdown` (`testMarkdown.test` / `metricViews.test`) and `testJson` (`testJson.testExecute` /
  `metricViews.testExecute`) are `PanelData` operations bound through `usePanelOperation` and triggered from the test
  dialog footer when `testOpen: true`. They share a single busy guard, read the live `definition` draft together with
  `testParameters` (selected via `testSource: "explicit"` or `"binding:<index>"`), and display Markdown preview/source
  or formatted JSON with truncation warnings via `<operation-result>` inside the result tabs without saving. JSON
  execution tests require the current draft status to be `PUBLISHED` (in addition to the owner's own executability check).

## Common practice

1. **Open the live form and fill edits before testing.** Use `present` on `/ontology/assets/metrics/detail` with
   `{ selected }`. Then use `fill_form` on `definition` to update `function.files`, `function.parameters`,
   `function.returnDef.columnLabels`, `function.logic`, `matchQuestions`, and any `bindings` rows directly on screen
   (follow `ontoplato-capability-builder` for package authoring, parameter declaration, and reuse criteria).
2. **Test the filled live draft on real data before saving.** With the draft loaded or filled in `definition`, use
   `present` to open the test dialog by setting `testOpen: true` (along with `testSource: "explicit"` or
   `"binding:<index>"`, optional `testTab: "markdown" | "json"`, and `testParameters`), then invoke `page_action` with
   `testMarkdown.test` (`metricViews.test`, Markdown output) or `testJson.testExecute` (`metricViews.testExecute`, raw
   JSON output with truncation metadata). Neither saves anything. Treat a truncated result as partial, never as the
   complete numbers.
3. **Save, publish, or discard.** When setting a never-published metric's `/status` to `PUBLISHED`, the form reveals
   `/publicationAccess/kind` (`self` for only me [default], `domain` for all domain members, or — for users with
   `authorization.policies.change` — `policy` for a specific object policy, which also reveals
   `/publicationAccess/policyId`) to choose its first-publication access scope. Invoke
   `page_action({ operation: "definition.save" })` (confirmed in conversation by default), or let the reader use the
   page header **Save** / **Discard** controls. Saving edits to an existing metric returns to
   `/ontology/assets/metrics`.
4. **Delete.** Confirm with the reader before invoking `remove.delete` (`metricViews.delete`); deletion reports the
   bindings removed with the metric and returns to `/ontology/assets/metrics` on success.

## Owner rules this page shows and never rejudges

- System metrics and workflow-pending metrics are read-only in the owner's form, with the owner's reason displayed above
  the fields.
- System metrics cannot be deleted: the owner marks `metricViews.delete` unavailable and the page hides the delete
  button (`hideWhenUnavailable: true`).
- Saving validates the full definition and bindings on the owner side and marks refused fields with the owner's reasons.
