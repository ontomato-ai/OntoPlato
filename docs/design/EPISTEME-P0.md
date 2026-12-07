# Episteme P0 implementation and local acceptance

Scope: every P0 requirement in the attached Episteme PRD, including L1 assertions, OCR, all upload formats, version differences, MCP writes, the term dictionary, and the embeddable object knowledge block. The smaller section 17 MVP is not the acceptance baseline.

## Technical implementation

- `data-engine-core/episteme` owns ordinary ontology classes, native Actions, domain-scoped PostgreSQL storage, source files, and reconstructible pgvector/keyword indexes.
- `workbench-server/services/episteme` owns parsing orchestration, published Definition scope resolution, protocol adaptation, and reranking. It queries facts through the ontology service rather than reading its tables.
- The installed Praxis workflow executes passage persistence, ontology-constrained L0/L1 extraction, index construction, and publication. Extraction requests and responses are immutable evidence linked to the verified workflow run.
- The workbench application owns upload, document metadata, source previews and highlighting, version comparisons, review, and terms. The registered object-detail projection reads current, authorized related knowledge through `instanceKnowledge`.
- Native Actions execute after ordinary Action admission. Target identity, source spans, ontology predicates, labels, version readiness, revision conflicts, and idempotency are checked by the fact owner.

## Development sequence

1. Establish immutable document/version/passage contracts, text offsets, and authorized retrieval invariants.
2. Implement the PostgreSQL fact store and native Action admission, then connect the Praxis workflow and actual embedding/model providers.
3. Add format parsers, OCR, source previews, L0/L1 extraction, metadata, lifecycle, and paragraph differences.
4. Register the application, shared capability-driven MCP tools/resources, term maintenance, and object knowledge projection.
5. Verify in an isolated local domain with synthetic documents; exercise browser, HTTP, MCP, model, database, and failure boundaries.

## Local acceptance ledger

Executed on 2026-12-07 in a task-owned domain and two task-owned databases. Existing deployment data was preserved. Credentials remain outside the repository.

| PRD requirement | Implementation and observed local evidence |
| --- | --- |
| F1.1 | Two multipart batches containing 14 documents: PDF, DOC/DOCX, PPT/PPTX, XLS/XLSX, Markdown, HTML, TXT, English/Chinese images, and English/Chinese scanned PDF; every document produced passages through the real workflow |
| F1.2 | Authenticated HTTP upload and standard MCP SDK `ingest_document` both completed with real Praxis run IDs |
| F1.3 | Same-byte deduplication reused the immutable version; explicit document updates created a second version; conflicting reuse of an idempotency key was rejected |
| F1.4 | Space, type, labels, owner, validity, and review dates are persisted; invalid validity windows rejected; parent labels propagated to existing evidence |
| F2.1–F2.2 | Real Poppler/LibreOffice/Tesseract execution; structure paths, text offsets, page coordinates and OCR; browser opened the source image and rendered its passage highlight |
| F3.1 | Existing object identifiers/names plus aliases generated authorized L0 links; ambiguous aliases remain reviewable proposals |
| F3.2 | Actual model produced `max_hours` property claims and `pump_at_site` relationship claims using the supplied ontology; both remain document claims |
| F3.3 | Reviewed mention bound to `max_hours`; object knowledge returned the passage ID in `propertyReferences`; the business table's `max_hours` remained null |
| F4.1 | Real keyword/vector/hybrid searches returned passages, including Chinese evidence; hybrid results used the configured model reranker and final fact-owner revalidation |
| F4.2 | Alias expansion, object type scope, and a real published Definition (`warranty_status = active`) constrained returned evidence |
| F4.3 | Space, document type, lifecycle, dates, object identity and object type filters; active-only default excluded drafts and expired documents |
| F5.1 | MCP SDK exercised search, passage/document/object knowledge reads, ingestion, feedback, and document/passage resources |
| F5.2 | Capability-derived tools; an unprivileged account received an empty tool list and direct native Action execution returned 403 |
| F6.1 | Two immutable versions, duplicate replay, unchanged/modified paragraph differences, and current-version-only search |
| F6.2 | Draft import, explicit draft search, publication, superseding version, expiry filtering, and offline state verified; overdue review notices were assigned to the document owner |
| Section 4.7 terms | Manual and reviewed aliases, type/property/object term targets, scoped alias expansion and MCP term resolution |
| Section 4.7 object block | Registered embeddable projection passed release checks; its owner read returned authorized passages/source links; browser object knowledge rendered without script errors |
| Cross-cutting | Real Spring Jackson boundary test; Action authorization denial; model/external egress refusal after label tightening; extraction input/output/run evidence; raw-source authorization; successful rebuild of 28 current passages from facts; four concurrent registrations yielded one version |

## Repeatable verification

`node scripts/episteme-acceptance.mjs` runs a synthetic isolated-space lifecycle and retrieval acceptance against an explicitly supplied local URL and token. See the paired public interface reference for configuration.

Final checks passed: 327 shared-contract tests; 134 targeted service/projection-read tests; 7 real-format parser integration tests; 6 Java governance, HTTP, and egress tests; 1 real PostgreSQL transaction test. TypeScript checks, Java reactor packaging, frontend packaging, targeted lint, documentation structural parity, and all built-in panel/application release validation passed.

The earlier isolated acceptance stack used the workbench on port 3006, gateway on port 18090, ontology service on port 18089, and Praxis on port 18602. The package and updated UI are now also installed in the existing local environment at `http://localhost:3002/#/episteme`. Two demonstration documents there verify basic reading/search/OCR; they do not replace the full isolated acceptance above. The repeatable 18-item demonstration procedure is documented in `docs/zh/capabilities/episteme-p0-demo.md` and its English counterpart.

## Practical limits

OCR is probabilistic: the Chinese image was read correctly, while the rasterized PDF fixture confused one character. Source highlighting makes that error inspectable. Office preview pagination depends on the installed fonts and LibreOffice version; unmatched blocks retain their exact structural path. Candidate/read limits are deliberately bounded and large-corpus performance has not been benchmarked. Optional production model and parser dependencies must be configured before ingestion.

Question answering, graph-neighborhood expansion, new-instance proposals, business-fact adoption, conflict management, and historical-version full-text retrieval are outside the PRD P0 scope. They were not used to replace any P0 acceptance item.

## Large presentation upload regression — 2026-12-07

A live upload on the existing port 3002 failed before parsing: the ontology Action endpoint rejected
multipart parameters with HTTP 413, and the workbench tried to parse its empty body as JSON, masking
that refusal as HTTP 503 / `Service unavailable`. A synthetic 3 MiB PPTX reproduced the failure.

Episteme now uses the JSON representation of the same Action execution endpoint, which delegates to
the existing admission, preview, workflow-proof, and execution path. A converter scoped to that request
envelope accommodates Base64 growth with bounded 68 MiB strings and a 72 MiB document limit; other
JSON and multipart limits are unchanged. The fact owner still enforces the 48 MiB original-file limit.
The adapter preserves non-JSON HTTP refusals, including 413, and the UI translates the upload-limit error.

Live validation on port 3002 uploaded the original 3 MiB fixture successfully, then published a 17 MiB
PPTX as version 2 of that test document. The reader displayed its extracted passage and highlighted
PowerPoint preview. Downloaded version-2 bytes matched the fixture SHA-256. These were synthetic
regression fixtures; the user's original presentation was not available for a direct retest.

Four transport tests, two real-Jackson Action request tests (including a 21 MiB string), two endpoint
access-baseline tests, and three UI workflow tests passed. Server/web typechecks, targeted lint,
frontend production build, and Java reactor packaging passed. The existing local workbench and
ontology containers were updated; the user's domain data and platform credentials were retained.

## Background ingestion and business ontology — 2026-12-07

The existing local environment on port 3002 now accepts browser uploads with HTTP 202 after source
registration. Parsing, extraction, indexing, and publication run from the existing Praxis Run Ledger.
A database lease and heartbeat permit recovery; encrypted caller delegation is cleared on completion,
and execution still passes normal live Action admission. No application-specific task database or
broader grants were introduced. The synchronous HTTP contract remains available with `?wait=true`;
MCP ingestion remains synchronous.

The nine knowledge classes, their fields, Actions, and workflow use Chinese display names while
retaining stable identifiers. Model synchronization adds internal knowledge relations and typed mention
references to the current domain's business types. In the verified local domain this produced 8 internal
relations and 10 business-type relations, including staff, organizations, papers, and students. Candidate
lookup follows the caller's type, field, and row permissions and supports names, identifiers, and accounts.

Observed on port 3002: a synthetic 17 MiB PPTX returned HTTP 202 in about 1.6 seconds and completed
in the background; another document linked to an existing staff record through its account; selecting
the staff class and searching that account returned the record and its knowledge passage. View source
opened the same passage and original line. A fresh synthetic Markdown upload completed after navigation
to Terms; the success notification appeared there and clicking it opened the active document. A parser
schema failure was exposed as a failed task, then recovered through retry after its fix. No business
attributes were written by these documents. Service-restart recovery was not exercised in the live stack.

Validation passed: 15 Praxis tests, 7 service/parser/transport tests, 4 UI tests, and 8 focused Java
boundary/workflow/access/object-query tests. Praxis, server, and web typechecks, frontend build, Java
packaging, and targeted lint passed. These checks extend the previous acceptance; they are not a rerun
of the full 18-item P0 suite in the existing business domain.

## Release review — 2026-12-07

The review used the 18 P0 items in section 4 of the original PRD. The acceptance ledger above
records the earlier format, extraction, and lifecycle checks. The final local review exercised
concurrent and sequential draft uploads, version differences, all three retrieval modes, expiry,
offline state, entity disambiguation and review, and index reconstruction. The MCP client ingested
a new document and exercised the read tools, term lookup, feedback, and both resource templates.
An unprivileged caller received no tools. Real parser tests verified searchable text and page
highlights for embedded images in mixed PDF and DOCX pages.

The on-device workbench showed 20 active demonstration documents across 19 accepted extensions.
The object detail projection displayed 10 passages across 9 documents for the demonstration
object. Opening a PDF result selected its passage and highlighted the matching page region.

The retriever consumes readable type, property, and object mappings as structured context for ABC.
Mappings require visibility of the target and model egress eligibility of the term's space.
Published Definition scopes intersect the request's object filters before retrieval and again after
reranking. The fixed workflow reuses completed parse and extraction work on retry.

Section 5 also describes tenant operations beyond the marked P0 acceptance items. Parser and model
choices currently follow deployment and domain settings. Per-space executor selection and
performance targets remain open.
