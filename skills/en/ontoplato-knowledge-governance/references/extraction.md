# Extract and Import Unstructured Business Knowledge

Follow this workflow whenever the user asks to turn raw source text into reusable business knowledge or to draft, add, or revise business definitions:

1. **Establish and register sources**: Read the complete relevant source with governance source commands (`read-input` for the current user message, or `read-history`/`read-evidence` for conversation history and text artifacts) and preserve all host-returned source IDs; never invent source IDs.
2. **Cross-check ontology and existing knowledge**: Read the ontology and existing business knowledge, then extract discrete, source-backed terminology, facts, and attributed statements. Preserve scope, dates, uncertainty, and original evidence; never invent rules, metrics, object classes, or relationships.
3. **Prepare `items`**: Give each entry a stable ID, concise title, complete readable text (including source attribution), tags, and registered `sourceIds`. Avoid duplicate imports—reuse an ID only for identical content.
4. **Choose the delivery path by task goal and runtime environment**:

## Direct Import of New Pending Entries

When the user explicitly asks to save or import extracted new entries as pending business knowledge, handle it directly—**do not ask again to confirm saving, and do not force opening live page forms item by item**:

- Register the sources and run [`import-pending`](commands.md) to submit new entries (`status = 0`) in the current hosted or external governance window.
- Report strictly from the server receipt: `imported` IDs are newly created pending entries (requiring administrator approval before taking effect), and `skipped` IDs already existed with identical title and text and were left unchanged (the receipt gives no approval status for skipped IDs). Never describe pending entries as active.

## Live Page Forms and Page Operations

Use live page tools (`present`, `fill_form`, `page_action`) only when **revising existing entries**, when the user explicitly asks to **review or edit in the live page form first**, when that form already holds unsaved edits, or when the user explicitly asks to **approve or delete existing entries**.

- **Prepare and fill forms**: Run `import-knowledge` and use each returned item's `page` (`/ontology/knowledge`) and `form`:
  - `mode: "create"`: Call `present({ target: item.page, state: { mode: "create", selected: null, formTarget: null } })` and fill the new entry with `item.form` (including `status: 0` for pending).
  - `mode: "update"`: Set `target = { className: "platform:BusinessKnowledge", primaryKey: item.id }`, call `present({ target: item.page, state: { mode: "edit", selected: target, formTarget: target } })`, and pass only changed fields (such as `knowledgeTitle`, `knowledgeText`, or `knowledgeTags`) to `fill_form`—**omit `status`** so the save preserves the current approval state, including approvals made after preparation.
  - Verify the mounted form's target in the page snapshot before calling `fill_form({ member: "form", values })`. When the user only wants a draft or review, keep the form open for inspection; when the user explicitly asked to save, invoke `page_action({ operation: "form.save" })` directly after filling so the platform handles confirmation under the active mode without another verbal confirmation step.
- **One form at a time**: The `form` member can display only one live form at a time. For multiple live-form items, process them one by one: if `form.save` returns `awaiting_confirmation`, the form is still unsaved—stop and hold remaining items for the next turn; proceed to the next item only after the receipt confirms `executed`.
- **Approval and deletion**: Only when the user explicitly asks to approve or delete existing entries and has the required permission, invoke the declared operations on `/ontology/knowledge` via `ontoplato-page-operator`, preserving platform authorization and confirmation. Never expand an import or review request into approval or deletion.

## Proposals and Existing-Entry Changes Without Page Tools

- When the user only asks to review, draft, or recommend without asking to save, do not write any business knowledge entries.
- In platform background/delegated runs or external runs without live page tools, there is no direct write command for updating, approving, or deleting existing entries; return structured proposals with their `sourceIds` and state clearly which changes remain unapplied and require an authorized user on the Business Knowledge page.

## Business Object Boundary

This workflow imports business knowledge only—never arbitrary business object instances or database tables. When the target is structured business facts, prepare an evidence-backed extraction and use an authorized Action or the configured external data-ingestion workflow. Report any missing capability rather than bypassing it with direct database or HTTP writes.
