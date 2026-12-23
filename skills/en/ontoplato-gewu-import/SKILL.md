---
name: ontoplato-gewu-import
description: Let the Agent parse any readable user file with its own code in the GeWu workbench, normalize it into standard Excel tables, then import it as a data source through import-file.
compatibility: Managed GeWu session; reuses ontoplato-gewu-modeling import-*, connection-test and datasource commands; never writes formal ontology.
---

# GeWu data quick import

## Goal

User file formats are unpredictable. Do not ask the platform to implement one parser per format, and do not stop at “unsupported”. **The Agent writes and runs one-off code in the workspace to read, parse and clean the original file, emits standard tables, then writes them through the same `import-file` entry.** The platform only handles deterministic table creation, schema writes and row materialization.

This preset loads `ontoplato-gewu-modeling`. Use only its bundled `scripts/modeling.mjs` commands `import-*`, `connection-test`, `datasource`, `overview`, `table`, `profile`; never call `write` for ontology.

## File import: Agent code → standard XLSX → import-file

1. Get the user's actual attachment path from this turn's readable-file context. Never guess host paths or read outside the workspace. Confirm the user wants a data source, not archive-only or modeling-only intent.
2. Inspect the original structure first. For a simple single-row-header Excel, optionally call `import-layout` or import directly. For other formats (JSON, JSONL, Parquet, XML, HTML, CSV, TSV, SQL dump, multi-sheet/multi-row-header/multi-block tables, etc.), write and run code **in the current workspace** to parse them; do not transcribe rows by hand.
3. Emit normalized `.xlsx` files in the workspace:
   - One sheet per business table; multiple sheets in one workbook can belong to one data source; give sheet names stable business meaning.
   - Row 1 of each sheet contains clean, unique, non-empty field names; row 2 onward contains business rows; no merged cells, formulas or multi-row headers.
   - Convert only real data: keep originals unchanged; record field mapping, row counts, dropped/converted records and reasons. Never invent, truncate or silently drop data.
   - Keep each file within the tool's 20 MB cap. For a large table split by rows without loss and report the parts.
   - Keep parser scripts/intermediate files in the workspace; do not use external accounts or leak sensitive contents from source files.
4. Re-read the generated `.xlsx` to verify sheet names, unique headers, actual row/column counts and key cells. Use `import-layout` if the layout is uncertain; a standard sheet can declare:
   ```json
   {"path":"<workspace normalized.xlsx path>","template_layout":{"rows":[{"row":1,"role":"field_name"}],"data_start_row":2}}
   ```
5. Call `import-file` (write input on stdin as JSON; the CLI reads the file itself and enforces 20 MB). After native confirmation it uploads, creates a file data source and calls the native onboarding pipeline. On `pending_confirmation` wait for the user; a successful receipt includes `datasourceId`, `datasourceName`, `sourceType`, `onboardingStatus`. If `onboardingStatus` is not `completed`, report it as still processing/pending refresh; verify the source with `overview` and schema/profile with `table`/`profile`.
6. Continue to modeling/mapping/quality/knowledge extraction only when the user explicitly asks. If parsing dependencies are missing, the original is unreadable, layout is ambiguous or a receipt fails, report the **specific error and confirmed partial results**; never call “upload succeeded” a completed import.

## Database quick onboarding

When the user supplies connection details and asks for a source, first validate read-only with `connection-test`, then submit `datasource` on stdin (only `name`, `type`, `description`, `tags`, `config`). Never repeat passwords or connection strings; `pending_confirmation` waits for native confirmation, and after `applied` read back the source name/ID with `overview`. Do not copy an entire database into the platform; only register the source and schema.

## API source onboarding

- `api-drafts` / `api-draft '{"draft_id":"..."}'` read the current project's API onboarding drafts.
- `api-source-apply` reads `op` on stdin: `create` (label and candidate spec), `update` (draft_id and changed fields), `probe` (draft_id plus resource_id/resource_ids/select_all) or `commit` (draft_id and datasource_name etc.). Writes run after native confirmation and return a receipt. Only call `commit` after explicit user confirmation; it is submitted with the platform confirmed flag. Required credentials still use the existing platform credential flow; never print secrets in chat or CLI receipts.

## Boundaries

- Document files (PDF/Word/PPT/Markdown etc.) are not data sources by default; only when the user explicitly asks to extract their tables and onboard them should you write code to extract normalized tables; archive/knowledge extraction belongs to `ontoplato-gewu-extraction` or the document library.
- Do not call an unparsed original, an unverified intermediate sheet or a failed import receipt imported; do not claim format support by guessing—use the actual script and receipt.
- Report only real results: source/table/row counts, parsing errors and admission exclusions from this turn's tools.
