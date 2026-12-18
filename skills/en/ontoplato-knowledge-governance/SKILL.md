---
name: ontoplato-knowledge-governance
description: "Systematically compile and review a domain's business knowledge and business model descriptions: use when the user says \"bring the rules in this policy or document into the platform\", \"summarize business rules from past conversations\", \"check existing knowledge for conflicts or outdated entries\", or \"produce a knowledge governance report\". Extracts source-backed knowledge from material or conversation history, imports it as pending, and maintains governance progress and reports. Use ontoplato-knowledge-submit to save a single rule from a conversation and ontoplato-model-builder to change the business model itself."
compatibility: Requires Node.js 24+, an OntoPlato ontology service URL, and credentials authorized for knowledge governance.
---

# Knowledge Governance

This skill governs systematic review of the existing business model (ontology) and business knowledge, extraction of source-backed knowledge from unstructured material or conversation history, permission-bounded pending imports, and persistent server-side governance work records.

Run commands from the workspace root as `node <this-skill>/scripts/governance.mjs <command> <json|@file>`, where `<this-skill>` is the directory containing this `SKILL.md`; `@file` paths are relative to the workspace root. Read [commands](references/commands.md) for all command arguments and receipts, and [extraction](references/extraction.md) for the unstructured knowledge extraction and import workflow.

## Stages and Task Routing

Identify which stage the user asked for and stop at that step without overreaching or adding redundant confirmations:

- **Current answer, review, or proposal only**: Clarifying a term's meaning, checking conflicts, drafting proposals, or updating the governance work record **never** writes business knowledge.
- **Explicit request to save or import new business knowledge**:
  - For a single business scope settled and requested for saving during a regular platform conversation, use `ontoplato-knowledge-submit` rather than duplicating its flow here.
  - When the user requests new entries, register sources following the [extraction workflow](references/extraction.md). Use `import-pending` inside or outside the platform to submit for review without opening a form or asking again.
  - Use live page forms only when the user explicitly asks to review or edit entries in the page form first, or when that form already holds unsaved edits.
- **Pending review (`status = 0`)**: Automated pending imports (`import-pending` and external `import-knowledge`) **can only create new pending entries (`status = 0`) and cannot update, approve, or delete existing business knowledge**. Report strictly from the server receipt—distinguish newly imported pending entries (`imported`) from unchanged existing entries (`skipped`, whose approval status is not implied by the receipt), and never describe a pending import as active.
- **Administrator approval and existing-entry changes**: Pending entries affect subsequent Q&A only after an administrator approves them. For revising existing entries, or when the user explicitly asks to approve or delete existing entries with the required permissions:
  - When live page tools (`present`, `fill_form`, `page_action`) are available, handle them through the `/ontology/knowledge` live form or declared page operations (see `ontoplato-page-operator`). When revising an existing entry, **fill only changed fields and omit `status`** to preserve its current approval state. When the user explicitly asks to save, approve, or delete, invoke the declared `page_action` directly so the platform enforces permissions and confirmation without bypassing formal approval.
  - Without live page tools, there is no direct command to update, approve, or delete existing entries; return structured proposals with `sourceIds` and state clearly which changes remain unapplied.

## Connection and Governance Write Windows

The script adapts connection resolution and governance write-window management to the runtime environment:

- **Platform-hosted runs**: The host injects `ONTOMATO_SKILL_SCENARIO=platform`, `ONTOMATO_GOVERNANCE_WINDOW_URL`, and `ONTOMATO_EXECUTION_CALLBACK`. Each command that uses the governance record resolves the active write window through that callback, persists only the record `id` in `work/.governance-platform-window.json` across turns, and lets the host close writes when the run ends or stops. **Never call `close` or switch to external `begin` in a platform run.**
- **External standalone runs**: Set `ONTOMATO_ONTOLOGY_URL` (or `ONTOMATO_URL`, deriving `/api/data-query`) and `ONTOMATO_GOVERNANCE_TK` / `ONTOMATO_API_KEY` / `ONTOMATO_TK` (falling back to `application.yml` in the current working directory or skill directory; `ONTOMATO_LANGUAGE` and `ONTOMATO_CORRELATION_ID` are optional). Run `begin` (`{"message":"Material to govern"}` with optional `id` to resume) to open an external window (the first ordinary command also opens one if none exists; external `begin` replaces the previous window, creates no runtime agent, and uses your own permissions), keep returned IDs in `work/.governance-run.json`, and run `close` when finished. Writes after expiry or close fail with HTTP 409—start a new round explicitly.
- **Target-domain prerequisites (Embedding model & external file sources)**:
  - Before invoking `import-pending` or external `import-knowledge` to write pending business knowledge, **the target domain must have a configured Embedding model** (`baseUrl`, `modelName`, `dimensions` in System Settings -> Model Settings). A fresh domain without an embedding model rejects imports with HTTP `422 MODEL_NOT_CONFIGURED` and performs zero writes.
  - `read-input` registers the text passed in `begin.message` and does not upload arbitrary local files directly. For short local documents outside the platform, pass the document text in `begin.message`; for long documents, split by section across resumed `begin` rounds (passing the same work record `id`) or register cited excerpts.

## Review and Governance Work Records

- Always preserve host-returned source IDs, original evidence, and uncertainty; never fabricate business rules, metrics, object classes, or relationships.
- Continuously save governance progress, reviewed entries, and issues in the server-side work record (`read-work-record`, `update-work-record`) so work survives across turns or context compaction and issues stay deduplicated (always update the same issue ID for the same disagreement).
- Confirming a term's meaning never saves a knowledge asset automatically.

## Governance Reports and In-App Links

For human-facing governance reports, follow the `ontoplato-report` skill: write an ordinary analysis report to `outputs/reports/<name>/report.md` and link it in your final reply. Include:

- a summary and review progress at the time of writing (`reviewed N / total M` when the total is known);
- each finding's category (`ontology`/`knowledge`/`data`), status (`proposed`/`pending`/`confirmed`), problem, current wording or state, proposed change, and basis;
- cited sources as short excerpts, linking business knowledge entries to `#/ontology/knowledge` and historical runs to that conversation (`#/agents/chat?sessionId=<sessionId>`).

The report is a snapshot at the time of writing; write a new version if later runs change findings. Keep `outputs/reports/<name>/report.md` and `#/...` page links as in-app relative paths (you may adapt link text to the reader's language): **never prepend any `ONTOMATO_*_URL` host domain and never use image syntax for page links**.

## Human Decision Protocol (`needsInput`)

Use the native `agent` tool for human decisions only when a business choice genuinely cannot be resolved from available evidence (such as choosing which recommendation to adopt or settling a conflicting definition). Do not use it to ask technical details or re-confirm an import the user already explicitly requested:

- `op: "send"`, `session: "parent"`, `needsInput: true`;
- include descriptive `options` with **exactly one** `isDefault: true`, plus `defaultAssumption`.

If there are too many decisions to ask at once, split them by priority across turns; readers may also reply directly in conversation.

## Delivery and blockers

When reporting back, use plain business terms to state which entries were imported as pending, which were skipped unchanged, and which proposals remain unapplied—keeping pending review clearly distinct from approved and active rules. Omit status codes, source IDs, and window files (such as `work/.governance-platform-window.json`) unless asked. When review shows that the business model itself needs changes, hand the proposal to `ontoplato-model-builder` (if the user can model) or to the domain's modeling owner.

- **Permission refused (403)**: state what was already imported or recorded and which step was refused, naming the specific permission from the response: for a missing governance or knowledge management operation, ask the domain administrator; for missing edit access to an existing entry being revised, follow the response to its author or the domain administrator. Never guess or reveal entries or sources hidden by the missing access.
- **No embedding model configured** (import returns `MODEL_NOT_CONFIGURED`): ask the domain administrator to configure one under the model settings in System Settings first. When the write window has expired or closed (409), start a new round as described above. None of these is a platform defect.
- Offer feedback through `ontoplato-feedback` only for a verified missing governance capability or a reproducible server-side error.
