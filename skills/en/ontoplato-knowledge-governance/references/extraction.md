# Extract and Import Unstructured Business Knowledge

Follow this workflow whenever the user asks to turn raw source text into reusable business knowledge or to draft, add, or revise business definitions:

1. **Establish and register sources**: Read the complete relevant source with governance source commands (`read-input` for the current user message, or `read-history`/`read-evidence` for conversation history and text artifacts) and preserve all host-returned source IDs; never invent source IDs.
2. **Cross-check ontology and existing knowledge**: Read the ontology and existing business knowledge, then extract discrete, source-backed terminology, facts, and attributed statements. Preserve scope, dates, uncertainty, and original evidence; never invent rules, metrics, object classes, or relationships.
3. **Prepare `items`**: Give each entry a stable ID, concise title, complete readable text (including source attribution), tags, and registered `sourceIds`. Avoid duplicate imports—reuse an ID only for identical content.
4. **Choose the delivery path for this run**:

## Live Page Mode

Run `import-knowledge` and use each returned item's `page` (`/ontology/knowledge`) and `form`:

- `mode: "create"`: Call `present({ target: item.page, state: { mode: "create", selected: null, formTarget: null } })` and fill the new entry with `item.form` (including `status: 0` for pending).
- `mode: "update"`: Set `target = { className: "platform:BusinessKnowledge", primaryKey: item.id }`, call `present({ target: item.page, state: { mode: "edit", selected: target, formTarget: target } })`, and pass only changed fields (such as `knowledgeTitle`, `knowledgeText`, or `knowledgeTags`) to `fill_form`—**omit `status`** so the save preserves the current approval state, including approvals made after preparation.
- Verify the mounted form's target in the page snapshot before calling `fill_form({ member: "form", values })`. Keep the form open for review, and call `page_action({ operation: "form.save" })` only when the user explicitly asks to save (by default the user confirms in conversation).

The `form` member can display only one live form at a time. For multiple items, present and fill one, wait for the user to review and save it and for the save to succeed, then proceed to the next. An `awaiting_confirmation` receipt leaves the form unsaved; hold remaining items for the next turn.

## Without Page Tools

- In a platform background or delegated run, when explicitly asked to import new pending entries, use [`import-pending`](commands.md) after registering sources.
- For updates, approvals, deletions, or proposals requiring review before saving, return structured items with their `sourceIds` and state clearly which changes remain unapplied.
- Outside the platform, use `import-knowledge` through an external governance window to import pending records: report `imported` IDs as newly imported and pending, and `skipped` IDs as already present and unchanged (the receipt gives no approval status for skipped IDs).

## Business Object Boundary

This workflow imports business knowledge only—never arbitrary business object instances or database tables. When the target is structured business facts, prepare an evidence-backed extraction and use an authorized Action or the configured external data-ingestion workflow. Report any missing capability rather than bypassing it with direct database or HTTP writes.
