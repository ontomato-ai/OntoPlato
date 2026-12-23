---
name: ontoplato-gewu-import
description: Quickly import readable Excel, CSV, TSV and SQL dump files as GeWu data sources, with template-layout suggestions and declared header structure when needed.
compatibility: Managed GeWu session; reuses ontoplato-gewu-modeling import-*, connection-test and datasource commands; never writes formal ontology.
---

# GeWu data quick import

## Goal

Register files or databases the user explicitly wants in this turn as project data sources, parse structure correctly and read it back. Do not silently turn “upload/archive” into modeling or knowledge extraction. The first native quick-import version supports **Excel (.xlsx/.xls), CSV, TSV and SQL dumps (.sql)**. JSON/Parquet and complex AI workbooks are not yet exposed natively; say so honestly and give a conversion or data-source-page next step instead of pretending they imported.

This preset loads `ontoplato-gewu-modeling`. Use only its bundled `scripts/modeling.mjs` commands `import-*`, `connection-test`, `datasource`, `overview`, `table`, `profile`; never call `write` for ontology.

## File quick import

1. Get the user's actual attachment path from this turn's readable-file context. Never guess host paths or read outside the workspace. Confirm the user wants a data source, not archive-only or modeling-only intent.
2. For Excel templates/multi-row headers, optionally read a layout suggestion first:

```sh
node "<actual skill directory>/scripts/modeling.mjs" import-layout '{"path":"<readable .xlsx/.xls path>"}'
```

The command is read-only for the project: it reads the local file into memory and uploads a temporary parsing request without creating a data source. It returns `suggested_layout` (per-row `role`, `data_start_row`) and preview rows. Treat the suggestion as a proposal for user confirmation; never override the user's declaration. CSV/TSV/SQL need no layout.
3. Import on stdin as JSON (do not embed bytes in command arguments; the CLI reads the path itself and caps it at 20 MB):

```json
{"path":"<readable file path>","template_layout":{"rows":[{"row":1,"role":"field_name"}],"data_start_row":2}}
```

Omit `template_layout` for simple single-row headers. Command: `import-file`. After native confirmation it uploads/creates a file source and calls the native file-onboarding pipeline to parse schema and materialize business rows. On `pending_confirmation` wait for the user; never claim imported. A successful receipt includes `datasourceId`, `datasourceName`, `sourceType`, `onboardingStatus`. If `onboardingStatus` is not `completed`, report it as still processing/pending refresh, not as tables/rows ready. Verify the source with `overview` and schema/profile with `table`/`profile`.
4. Only continue to modeling/mapping/quality/knowledge extraction when the user explicitly asks. Do not invent unsupported SQL syntax or missing-primary-key findings the native receipt does not provide; report the real error.

## Database quick onboarding

When the user supplies connection details and asks for a source, first validate read-only with `connection-test`, then submit `datasource` on stdin (only `name`, `type`, `description`, `tags`, `config`). Never repeat passwords or connection strings; `pending_confirmation` waits for native confirmation, and after `applied` read back the source name/ID with `overview`. Do not copy an entire database into the platform; only register the source and schema.

## API source onboarding
- `api-drafts` / `api-draft '{"draft_id":"..."}'` read the current project's API onboarding drafts.
- `api-source-apply` reads `op` on stdin: `create` (label and candidate spec), `update` (draft_id and changed fields), `probe` (draft_id plus resource_id/resource_ids/select_all), or `commit` (draft_id and datasource_name etc.). Writes run after native confirmation and return a receipt. Only call `commit` after explicit user confirmation; it is submitted with the platform confirmed flag. Required credentials still use the existing platform credential flow; never print secrets in chat or CLI receipts.
## Boundaries

- Document files (PDF/Word/Markdown etc.) are not data sources; archive/knowledge extraction belongs to `ontoplato-gewu-extraction` or the document library.
- Do not call unsupported JSON/Parquet or complex multi-header/multi-block workbooks supported; suggest normalizing to a supported format or using the existing source-page entry.
- Report only real tool results: source/table/row counts, parse errors and admission exclusions. “Upload succeeded” is not “data import completed”.
