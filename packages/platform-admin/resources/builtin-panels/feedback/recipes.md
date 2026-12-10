# User feedback records

This page lists the feedback the domain's users gave on query answers and analysis-task results. Nothing on this page
modifies feedback records.

- The list reads the owner's `query` read of `platform:FeedbackRecord` with numbered server pagination (`page`/`size`/`total`, 20 records per page).
- The current applied filters live in the panel state fields `search` (keyword), `sourceType` (`all`, `qa`, `analysis_task`)
  and `rating` (`all`, `like`, `dislike`). All three are deep-linkable: read them to learn what the reader is looking
  at, set them to change the filters, or open an address carrying them.
- `selected` is the feedback record opened in the detail dialog. Read the owner `record` for its user, source, rating,
  turn key, user input, assistant output, feedback text, and related ID to interpret or summarise it.
- To summarise or group feedback, first read the current filter state, then read the selected record or ask the
  reader which records matter.
- The `export` operation (member `exportCsv`, owner `feedback.export`) downloads a CSV of every record matching the
  applied filters (not just the visible page), or returns a readable empty receipt when zero records match. Its input
  is `{search?, sourceType?, rating?, timeZone}`; pass the current filter values and the reader's IANA time zone.
- The `diagnose` row action (member `list`, owner `feedback.diagnose`) diagnoses the rated answer: it starts a new
  quality diagnosis session whose first message names the record's conversation and run, and opens it beside this page.
  It shows only to readers who can open the diagnosis conversation and use its agent.
- **Add to test cases** in the record detail (member `addCase`, owner `autotestCaseSet.addCase`) adds the record's question
  to a test case set. It is the reader's own step: the owner refuses it when an agent invokes it, so point the reader to
  the button instead. It shows only to readers who may edit test case sets.
