# Episteme Knowledge Interfaces

Episteme provides document ingestion, ontology links, evidence retrieval, and object knowledge projections within an OntoPlato domain; this page describes the implementation boundaries and local acceptance checks.

## Components and storage

| Component | Location | Responsibility |
| --- | --- | --- |
| Ontology kernel | `packages/data-engine-core/.../episteme/` | Knowledge classes, native Actions, authorized queries, source files, and derived indexes |
| Protocol adapter | `packages/workbench-server/src/services/episteme/` | Parser orchestration, Definition scopes, reranking, and capability catalogue |
| Local parser | `packages/workbench-server/resources/episteme/` | Poppler, Tesseract, LibreOffice, and Office XML parsing |
| Workbench | `apps/workbench/web/src/episteme/` | Upload, search, reading, highlighting, version comparison, review, and terms |
| Object projection | `packages/ontology-manager/resources/builtin-panels/object-detail/projections.json` | Embeddable related knowledge using the registered `instanceKnowledge` read |

Installation adds an `episteme` data source route and a separate PostgreSQL schema to the current domain, preserving business data sources. Original file bytes are stored with SHA-256 version deduplication; updating a document requires an explicit `document_id`. Matching filenames never overwrite a document automatically.

## Interfaces

| Interface | Purpose |
| --- | --- |
| `POST /api/episteme/install` | Domain administrator installation of classes, Actions, workflow, and application entry authorization |
| `GET /api/episteme/spaces` | Read authorized knowledge spaces |
| `GET /api/episteme/documents?space_id=…` | Read documents in a space |
| `POST /api/episteme/upload` | Multipart `files`, JSON `metadata`, and `Idempotency-Key`; HTTP 202 background processing by default, `?wait=true` for synchronous completion; at most 10 files, 64 MiB total, 48 MiB per file |
| `GET /api/episteme/ingestions?space_id=…` | Background tasks, stages, and results for this caller’s readable documents in the space |
| `GET /api/episteme/object-types` | Business types and fields readable by the caller |
| `POST /api/episteme/object-options` | Search objects in the selected type by name, identifier, or account |
| `POST /api/episteme/refresh-model` | Administrator synchronization of Chinese labels and existing business relations without new role grants |
| `POST /api/episteme/search` | Keyword, vector, or hybrid search; current active versions by default |
| `GET /api/episteme/documents/:id` | Document, versions, passages, mentions, and assertions |
| `GET /api/episteme/documents/:id/diff?from=…&to=…` | Passage differences between the current parse revisions of two versions |
| `GET /api/episteme/versions/:id/source` | Authorized original file; add `page` for a PDF, Office, or image preview |
| `POST /api/episteme/actions/:operation` | Execute a knowledge Action under the current caller's permissions |
| `POST /api/episteme/object-knowledge` | Linked passages, document claims, and property passage references |
| `POST /mcp/episteme` | Streamable HTTP MCP; capabilities generated under caller authorization on every request |

Upload metadata contains `space_id`, `title`, and optional `document_id`, `document_type`, `owner_id`, `labels`, `effective_from`, `effective_to`, `review_at`, and `activate`. Active documents past their validity or review date enter the review-due list; their owner sees a notice in the document library and can update the review date. Dates use ISO 8601; `activate: false` retains the processed version as a draft. A new version upload accepts one file.

Ingestion registration uses the JSON form of the same `POST /action/execute` endpoint, retaining Action authorization and idempotency while avoiding multipart field limits on Base64 file content. A dedicated bounded Action JSON converter accommodates Base64 expansion; other JSON and multipart endpoints retain their existing limits. Knowledge files remain limited to 48 MiB each and 64 MiB per batch. Upstream size refusals retain HTTP 413 instead of becoming a generic 503.

Search accepts `query`, `space_id`, `mode`, `limit`, `object_ids`, `object_type`, `document_type`, `state`, `from`, `to`, and optional `definitionId` and `parameters`. `state` supports `active`, `draft`, and `offline`; `from` and `to` filter version creation time. Published Definitions execute on the server; an empty scope never falls back to the full corpus.

Background ingestion returns HTTP 202 with document, version, and run identifiers, so the upload dialog can close while processing continues. Praxis persists parsing, extraction, indexing, and publication. Query status through `GET /api/episteme/ingestions?space_id=…`; completion or failure notifications continue across workbench pages. The worker stores this caller's delegation encrypted, rechecks normal Action authorization during execution, and clears the delegation afterward. Expired or revoked credentials cause failure rather than privilege elevation. Use `POST /api/episteme/upload?wait=true` for the earlier synchronous response contract; MCP ingestion remains synchronous.

`GET /api/episteme/object-types` returns business types and fields readable by the caller; `POST /api/episteme/object-options` searches names, identifiers, or accounts within the selected type. Both enforce ontology field and row permissions. Object knowledge uses Chinese type labels and a searchable object picker. Administrators can call `POST /api/episteme/refresh-model` to synchronize Chinese classes, fields, internal relationships, and mention references to existing business types. Stable identifiers and physical tables remain compatible; business objects and role grants are unchanged.

## Models and authorization

Ingestion uses a four-step Praxis workflow to submit passages, extract mentions and assertions, index, and publish. L0 candidates come from readable object identities, names, and terms; ambiguous candidates require review. L1 uses only existing ontology attributes, relationships, and objects accessible to the caller. Model results are document claims and do not update business fields.

Model extraction runs inside an admitted Action; its input, output, and run identity are stored in `episteme_extraction`. Writes use Action admission, object authorization, and idempotent transactions; publication checks the document revision and requires completed indexing. Downloading an original file requires access to every passage in it.

Keyword indexes use CJK characters and bigrams; vector indexes use the domain's configured embedding model. Hybrid search uses RRF and the domain chat model for reranking, then revalidates current versions, lifecycle, filters, and authorization before returning.

`EPISTEME_EXTERNAL_LABELS` lists labels allowed for external output, defaulting to `public`; empty labels permit output and unknown labels deny it. `EPISTEME_MODEL_LOCAL=true` is only for deployments whose administrator has verified that the model runs locally, and does not bypass external MCP output checks. Space labels propagate to documents, passages, mentions, and assertions; tightening parent labels does not preserve old output permissions.

MCP capabilities include `search_knowledge`, `get_passage`, `get_document`, `get_object_knowledge`, `resolve_term`, `ingest_document`, and `submit_feedback`. Resource templates are `episteme://document/{id}` and `episteme://passage/{id}`. Callers without the corresponding capability do not see the tool.

## Parsing and locations

Supported formats are PDF, DOC/DOCX, PPT/PPTX, XLS/XLSX, Markdown, HTML, images, and plain text. Scanned PDFs and images use OCR. Office XML preserves block, slide, worksheet row, and cell locations; LibreOffice previews and text matching provide page coordinates. Blocks without a match retain their structural path instead of invented coordinates.

Text spans use zero-based, end-exclusive UTF-16 offsets; line numbers start at 1. PDF coordinates use points; OCR coordinates use pixels in a 150 DPI render, converted by the reader for highlighting. Office pagination and OCR accuracy depend on fonts, layout, and scan quality; readers can verify the original source.

`EPISTEME_PYTHON`, `EPISTEME_OFFICE_COMMAND`, and `EPISTEME_OCR_LANGUAGES` override the executables or languages; defaults are `python3`, `libreoffice`, and `chi_sim+eng`. `EPISTEME_EMBEDDING_BATCH_SIZE` controls embedding request batches, default 8, range 1–64, and must not exceed the model provider limit. Production images contain these dependencies. Parser timeouts, missing dependencies, and empty text fail explicitly rather than publishing an empty version.

## Workbench pages

The application is named “Ontology-enhanced knowledge base” and follows Object browser in the business section. Its technical route remains `/episteme`.

Use **Ontology-enhanced knowledge base** in the sidebar to open Documents, Knowledge search, Terms, or Object knowledge. Documents supports name, status, type, and review-due filters. **Upload documents** opens a form for files, metadata, validity, and publication. A new version requires an existing document as its upload destination.

Open a document name to read its source or text on the left and switch between Passages, Pending review, and Version comparison on the right. Selecting a passage locates its source. **Edit details** changes metadata; **More actions** offers Upload new version and Take offline. Create terms or select an existing row to edit one; select an object type, then search and select an existing object to load Object knowledge. Navigation, forms, and lifecycle labels follow the system language and theme.

The entry remains `/episteme`; `view=search|terms|objects` selects an application page, while `documentId` and optional `passageId` locate a document and evidence. Closing or leaving an edited form prompts for unsaved changes.

The page header opens **Document processing** in a separate drawer, keeping task history out of the reader and tables. Class/object selectors are shared by Object knowledge, term editing, and mention review; property terms select an existing property of the chosen class. Dialogs and the task drawer scroll independently, and controls stack in narrow windows.

## Local acceptance

Use an isolated domain and synthetic documents. This script creates a space in the selected domain and checks drafts, publication, versions, deduplication, differences, three retrieval modes, expiry, and offline state; credentials come from the environment and are not written to files or logs.

```bash
EPISTEME_BASE_URL=http://127.0.0.1:3000 EPISTEME_TOKEN="$ACCEPTANCE_TOKEN" node scripts/episteme-acceptance.mjs
pnpm --filter @ontomato/workbench-server exec vitest run src/services/episteme/__tests__ --minWorkers=1 --maxWorkers=2
```

Install Poppler, LibreOffice, Tesseract, and language data before running real-format integration tests. Candidate and scope queries are capped at 10,000 rows and fail explicitly on truncation; large-scale capacity has not been verified. Question answering, graph neighborhood expansion, new-object creation, business-fact adoption, and full-text retrieval of historical versions remain outside this scope.
