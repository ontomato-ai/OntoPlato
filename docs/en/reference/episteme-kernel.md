# Episteme Knowledge Interfaces

Episteme provides document ingestion, ontology links, evidence retrieval, and object knowledge projections within an OntoPlato domain; this page describes the implementation boundaries and local acceptance checks.

The ontology-enhanced knowledge base is a built-in application. At startup, domains without an installation receive the knowledge model, Actions, workflows, an empty default knowledge space, and entry and operation grants for existing domain administrator roles. Administrators without full-data access receive a read policy limited to knowledge classes. Domains created while the system is running are initialized in the same way, without a manual installation step. Existing installations continue resource reconciliation while retaining spaces, documents, and role grants; restarting does not restore policies deliberately deleted by administrators. Regular members require role-based grants, and deployment does not import demonstration documents.

See [Knowledge access and scenario scopes](../capabilities/knowledge-access.md) for inherited access and Agent document scopes.

## Components and storage

| Component | Location | Responsibility |
| --- | --- | --- |
| Ontology kernel | `packages/data-engine-core/.../episteme/` | Knowledge classes, native Actions, authorized queries, source files, and derived indexes |
| Protocol adapter | `packages/workbench-server/src/services/episteme/` | Parser orchestration, Definition scopes, reranking, and capability catalogue |
| Local parser | `packages/workbench-server/resources/episteme/` | Poppler, Tesseract, LibreOffice, and Office XML parsing |
| Workbench | `apps/workbench/web/src/episteme/` | Upload, search, reading, highlighting, version comparison, review, and terms |
| Object projection | `packages/builtin-panels/ontology/object-detail/projections.json` | Embeddable related knowledge using the registered `instanceKnowledge` read |

Installation creates a separate PostgreSQL schema in the platform database and manages storage routing for knowledge classes internally without altering the domain's business data source configuration or writing platform database credentials into business configuration. Original file bytes are stored with SHA-256 version deduplication; updating a document requires an explicit `document_id`. Matching filenames never overwrite a document automatically.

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
| `POST /api/episteme/object-backlinks` | Confirmed mentions in current effective versions for an object; reviewers also receive candidates, with quotations, context, and versions |
| `POST /api/episteme/document-links` | Readable objects with confirmed mentions and source evidence in a selected document version |
| `POST /mcp/episteme` | Streamable HTTP MCP; capabilities generated under caller authorization on every request |

Upload metadata contains `space_id`, `title`, and optional `document_id`, `document_type`, `owner_id`, `labels`, `effective_from`, `effective_to`, `review_at`, and `activate`. Active documents past their validity or review date show date reminders, identifying “Validity expired” or “Review date reached” and the relevant date. Owners can filter due documents and select “Manage reminder” to check and update dates, or take documents offline when no longer in use. Confirming mentions and claims in “Pending review” does not extend validity or change the review date. Dates use ISO 8601; `activate: false` retains the processed version as a draft. A new version upload accepts one file. Owners display the member name, falling back to the account name. Upload and metadata forms search domain members by name or account; `owner_id` remains the member identifier in storage. If a name is unavailable, the existing owner is retained without displaying a numeric identifier as the name.

Click **New knowledge base** beside **Knowledge space** in the left navigation and enter a name. The new space becomes selected; documents, search, terms and the document graph are read within that space. Creating a space does not automatically create personal or department permissions; platform permission policies still govern access.

The upload panel's **Chunk settings** accepts a chunk length of 200–16000 UTF-16 code units (default 1600) and an overlap of 0–2000 (default 0, smaller than the chunk length). The upload metadata field is `chunking: {"maxLength":1600,"overlap":0}`; options are stored with the immutable version in `chunking_json`. Reuploading identical bytes with different options creates a new version. Parsing preserves paragraphs, headings and source locations, splits long text with accurate source offsets, and retains whole tables and images. Options apply only to this upload; existing versions are not reprocessed.

The reader's document relationships view supports manual **References**, **Supplements**, **Supersedes** and **Related** links within the same knowledge base, with notes and removal. Direction runs from the source to the target document; removal archives the link. **Supersedes** does not automatically take the old document offline. The document graph shows both manual links and shared-object connections; selecting a connection shows its type, direction and note. Writes use the `save-document-relation` Action, require operation permission on the source document and readable access to both documents and their space. Reads revalidate both endpoints. Manual links are stored in `episteme_document_relation` and do not represent confirmed claims from source text.

Ingestion registration uses the JSON form of the same `POST /action/execute` endpoint, retaining Action authorization and idempotency while avoiding multipart field limits on Base64 file content. A dedicated bounded Action JSON converter accommodates Base64 expansion; other JSON and multipart endpoints retain their existing limits. Knowledge files remain limited to 48 MiB each and 64 MiB per batch. Upstream size refusals retain HTTP 413 instead of becoming a generic 503.

Search accepts `query`, `space_id`, `mode`, `limit`, `object_ids`, `object_type`, `document_type`, `state`, `from`, `to`, and optional `definitionId` and `parameters`. `state` supports `active`, `draft`, and `offline`; `from` and `to` filter version creation time. Published Definitions execute on the server; an empty scope never falls back to the full corpus.

Background ingestion returns HTTP 202 with document, version, and run identifiers, so the upload dialog can close while processing continues. Praxis persists parsing, indexing, publication, and ontology enrichment. Query status through `GET /api/episteme/ingestions?space_id=…`; completion or failure notifications continue across workbench pages. The worker stores this caller's delegation encrypted, rechecks normal Action authorization during execution, and clears the delegation afterward. Expired or revoked credentials cause failure rather than privilege elevation. Use `POST /api/episteme/upload?wait=true` for the earlier synchronous response contract; MCP ingestion remains synchronous.

`GET /api/episteme/object-types` returns business types and fields readable by the caller; `POST /api/episteme/object-options` searches names, identifiers, or accounts within the selected type. Both enforce ontology field and row permissions. Object knowledge uses Chinese type labels and a searchable object picker. Administrators can call `POST /api/episteme/refresh-model` to synchronize Chinese classes, fields, internal relationships, and mention references to existing business types. Stable identifiers and physical tables remain compatible; business objects and role grants are unchanged.

## Models and authorization

Praxis submits passages, builds the index, publishes when requested, and then extracts mentions and claims. Enrichment failure is tracked for retry while the base index remains available. Model-restricted documents receive a keyword index subject to the existing read and egress controls. L0 candidates come from readable object identities, names, and terms; ambiguous candidates require review. L1 uses only existing ontology attributes, relationships, and objects accessible to the caller. Model results are document claims and do not update business fields.

Model extraction runs inside an admitted Action; its input, output, and run identity are stored in `episteme_extraction`. Writes use Action admission, object authorization, and idempotent transactions; publication checks the document revision and requires completed indexing. Downloading an original file requires access to every passage in it.

Keyword indexes use CJK characters and bigrams; vector indexes use the domain's configured embedding model. Questions use hybrid retrieval by default, with RRF fusion and configurable reranking and relevance threshold. Questions fall back to keyword retrieval when vectors are unavailable or the current model needs an index rebuild. Passage context and search results still pass version, filter, and permission checks.

`EPISTEME_EXTERNAL_LABELS` lists labels allowed for external output, defaulting to `public`; empty labels permit output and unknown labels deny it. `EPISTEME_MODEL_LOCAL=true` is only for deployments whose administrator has verified that the model runs locally, and does not bypass external MCP output checks. Space labels propagate to documents, passages, mentions, and assertions; tightening parent labels does not preserve old output permissions.

MCP capabilities include `search_knowledge`, `get_passage`, `get_document`, `get_object_knowledge`, `resolve_term`, `ask_knowledge`, `ingest_document`, and `submit_feedback`. Resource templates are `episteme://document/{id}` and `episteme://passage/{id}`. Callers without the corresponding capability do not see the tool.

## Parsing and locations

Supported formats are PDF, DOC/DOCX, PPT/PPTX, XLS/XLSX, Markdown, HTML, images, and plain text. Scanned PDFs and images use OCR. Office XML preserves block, slide, worksheet row, and cell locations; LibreOffice previews and text matching provide page coordinates. Blocks without a match retain their structural path instead of invented coordinates.

Text spans use zero-based, end-exclusive UTF-16 offsets; line numbers start at 1. PDF coordinates use points; OCR coordinates use pixels in a 150 DPI render, converted by the reader for highlighting. Office pagination and OCR accuracy depend on fonts, layout, and scan quality; readers can verify the original source.

`EPISTEME_PYTHON`, `EPISTEME_OFFICE_COMMAND`, and `EPISTEME_OCR_LANGUAGES` override the executables or languages; defaults are `python3`, `libreoffice`, and `chi_sim+eng`. `EPISTEME_EMBEDDING_BATCH_SIZE` controls embedding request batches, default 8, range 1–64, and must not exceed the model provider limit. Production images contain these dependencies. Parser timeouts, missing dependencies, and empty text fail explicitly rather than publishing an empty version.

## Workbench pages

The application is named “Ontology-enhanced knowledge base” and follows Object browser in the business section. Its technical route remains `/episteme`.

Use **Ontology-enhanced knowledge base** in the sidebar to open Documents, Knowledge search, Terms, or Object knowledge. Documents supports name, status, type, and review-due filters. **Upload documents** opens a form for files, metadata, validity, and publication. A new version requires an existing document as its upload destination. **Preview chunks** shows page coverage and findings such as low OCR confidence, possible encoding artifacts, and repeated text, with previews of the first 100 chunks. You can exclude noise or supply corrected retrieval text while keeping the original text and coordinates. **Reprocess chunks** creates a version from the saved source and new settings. **Index status** shows coverage for the current embedding model and offers a rebuild to authorized users. Evaluations can compare retrieval settings using Recall@K, nDCG and citation hits, and record cases where insufficient evidence is expected.

Open a document name to read its source or text on the left and switch between Passages, Pending review, and Version comparison on the right. Selecting a passage locates its source. **Edit details** changes metadata; **More actions** offers Upload new version and Take offline. Create terms or select an existing row to edit one; select an object type, then search and select an existing object to load Object knowledge. Navigation, forms, and lifecycle labels follow the system language and theme.

The entry remains `/episteme`; `view=search|terms|objects|governance` selects an application page, while `documentId` and optional `passageId` locate a document and evidence. Closing or leaving an edited form prompts for unsaved changes.

The page header opens **Document processing** in a separate drawer, keeping task history out of the reader and tables. Class/object selectors are shared by Object knowledge, term editing, and mention review; property terms select an existing property of the chosen class. Dialogs and the task drawer scroll independently, and controls stack in narrow windows.

### Backlinks and document connections

**Backlinks** on the Object knowledge page reads current effective source versions for the selected object type and identifier. Readers see **Confirmed mentions**; reviewers with the `review` Action permission also see **Candidate mentions** and can use **Review link** to check quotations, change the target object, or reject a mention. Counts are separate, and documents and passages are filtered by the current reader's permissions. Results are grouped by source document, with collapse controls, document-name sorting, and filters for type and source text; each page contains 10 document groups. Evidence consistently shows the version, publication state, and location. Expand context individually or across results, with the exact mention highlighted.

Confirming or correcting a link affects only that mention. It does not automatically add its wording to Terms or adopt a document claim as a business fact. **Add alias** is a separate operation requiring the `save-term` Action permission and a save in the term form; existing terms are retained. Check the type, identifier, and readable properties when choosing between objects with the same name.

**Document connections** in the reader starts from the version being read and initially shows only objects with confirmed mentions. Selecting an object expands other current effective documents in the same space that mention it. Selecting a document shows evidence from both sources and lets readers open the corresponding versions. Object lines mean “Mention”; manual document relationships are shown separately. Neither represents a verified business fact. Connections use the full reading area. Switching between **Graph** and **List** retains the selection. Search objects by name, type, or identifier; filter related documents by type or source text. Each column shows 8 items per page, with pagination to reach all readable results. Hovering or focusing an object highlights its connections. Lines support mouse and keyboard interaction; selecting a related document's line brings its evidence into view. Narrow windows stack nodes and evidence columns vertically. Changing a filter or version clears evidence that no longer belongs to the displayed results.

Interactions reference Obsidian's official [Backlinks](https://help.obsidian.md/plugins/backlinks), [Graph view](https://help.obsidian.md/plugins/graph), and [Page preview](https://help.obsidian.md/plugins/page-preview) while preserving Episteme's permission, version, and fact boundaries.

The `object-backlinks` request contains `space_id`, `class_name`, and `object_id`; `document-links` contains `document_id` and optional `version_id`. Response fields `quoteStart` and `quoteEnd` are UTF-16 offsets into the source paragraph, with an exclusive end, for highlighting the correct occurrence of repeated text. Historical citations preserve `versionId`; an unavailable cited passage does not cause the current version to be substituted as evidence. Candidate mentions are existing extraction proposals; the panel does not scan for or create new mentions. Note editing, personal spaces, evidence boards, and Markdown vault export are not provided.

## P1: Answers, structured evidence, and governance

Tables are stored in passages with `kind=table` and `structure_json`, including headers, rows, and original row locations. Each nonempty row also becomes `kind=table_row` evidence. Office, HTML, Markdown, and aligned PDF columns render as tables. Complex merged cells and PDFs without stable column alignment still require source verification.

Images and scanned pages retain original media references. The domain chat model accepts bounded image input to produce a visual description separately from OCR. `GET /api/episteme/images/:passageId` rechecks passage, document, and version permissions. If the model is unavailable or source labels prohibit egress, the image and OCR remain, with `description_state=unavailable|restricted`; OCR is never presented as a visual description. `EPISTEME_VISION_MODEL` selects a domain visual model; otherwise the default chat model is used.

`POST /api/episteme/search` accepts `version_scope=current|history|all` and optional `version_ids`. Current versions remain the default. Historical hits include version numbers and a history marker. `neighborhood` requires one object type and one object ID, and expands only readable one-hop relationships listed in the administrator's comma-separated `EPISTEME_NEIGHBOR_RELATIONSHIPS`, with at most 30 neighbors. Identities remain qualified by type.

`POST /api/episteme/answer` accepts `space_id`, `query`, `route=auto|narrative|fact|mixed`, version scope, and an optional object. Document questions retrieve passages; statistics and current attributes use the existing Retriever through ABC and MQL. Mixed questions split into both paths. Every sentence cites evidence; insufficient evidence returns `insufficient`, and a mixed question supported by only one path returns `partial`. Fact results cite the Retriever's formal datasets and display readable columns without forwarding business data to the document synthesis model. The workbench opens citations from answers, search results, and object knowledge in a right drawer and preserves the current page. Search filters let readers select a published Definition and supply its declared parameters.

Answers use compact paragraphs with numbered citations at the end of each sentence. Citations open the exact source version; repeated sources keep the same number, and the complete source list starts collapsed. The evidence label reflects the actual citations: documents, business facts, or both. Footer actions copy the answer with numbered source titles, mark it helpful, or report an issue. Reports require a reason and accept optional details; other issues require details. The submitted state appears only after success, and failures preserve the input for retry. Feedback enters knowledge governance review without directly changing source documents or business data.

The SDK's `createKnowledgeClient` uses the caller's authenticated JSON transport, with ingestion, answers, search, passages, documents, object knowledge, terms, health checks, and feedback. REST `POST /api/episteme/capabilities/:name` and MCP compile the same authorized capability surface. `inspect_knowledge_health` lets the knowledge governance agent inspect a selected space; external reports exclude sources whose labels prohibit egress and workbench QA snapshots. MCP `ask_knowledge` returns cited document answers. Business fact answers currently run in the workbench; active agents continue to use their own `agent_channel` Retriever capability and identity.

Publication continues lineage, mentions, and confirmed claims for unchanged passages; changed evidence requires review, while deleted or offline evidence is invalidated. Derived answers, articles, and unapplied proposals become stale after source changes. Adopted business facts remain, with independent evidence state. Health checks account for other current evidence supporting the same fact.

Knowledge governance includes health checks, feedback, knowledge gaps, QA history, articles, evaluations, and object coverage by type. Object coverage uses the caller's authorized object counts; document coverage still uses active documents. Reviewed document answers become searchable after source validation. Fact answer records remain visible only to their retrieval owner. Evaluations retain expected and actual citations, hits, latency, model selection, and parser revision. Object summaries and topic articles support sentence citations and human edits; generation never replaces a human edit. Object knowledge shows the current summary, live attributes, and one-hop relationships. Regeneration creates a separate article, retaining human revisions. Evaluations support individual questions and a whole-set regression.

### Optional extensions

Both extensions default to off: `EPISTEME_FACT_ADOPTION=true` enables instance proposals and adoption, while `EPISTEME_MODEL_COAUTHORING=true` enables schema proposals. An administrator installs or refreshes definitions and grants access through existing policies. Base knowledge features remain usable with both extensions disabled.

Instance proposals can select a source document and existing object type. Table identifier columns produce row-backed proposals; textual candidates require an identifier and exact evidence quotation. Reviewers inspect similar existing objects and confirm identity before a separate Praxis approval. Creation requires complete identity visibility so hidden objects cannot be treated as absent.

Adoption accepts confirmed claims with current evidence. The adoption view shows the live value, document claim, and source; conflicts never overwrite business values. Configure `EPISTEME_ADOPTION_ACTIONS` as a JSON array mapping domain, class, and predicate to published business Actions. Each entry includes `domain`, `class_name`, `predicate`, `action_id`, `key_parameter`, `value_parameter`, and `labels`; instance creation uses `predicate=__create__`. The Action's frozen write scope must match and target classification must cover source labels. Execution uses the adopter's current credential. Actions requiring approval also specify `workflow_id`; adoption continues after Praxis approval. The target step must use `execute`, and rejection performs no business write. `twoKeys` checks distinct approvers before calling the business Action. Offline sources invalidate evidence without rolling back business facts.

Schema proposals cite at least two independent documents and explain the closest existing model and why it cannot be reused. A separate human approval Action calls existing model management and rechecks change permission. New types use the domain's managed PostgreSQL source. Automatic property storage changes are limited to new types managed by that source; existing business-source owners prepare their own columns. Approved types can backfill instance proposals from their evidence, still requiring identity review and business Action adoption.

## P2 capabilities

Administrators can configure `EPISTEME_CONNECTORS` as a JSON array, for example `{"id":"shared","kind":"directory","root":"/path/to/documents"}` or `{"id":"website","kind":"web","url":"https://docs.example.com/page","filename":"page.html"}`. After creating a source in a space, its owner can sync it manually. Sync uses the document ingestion and publication flow, retains the document and version for each source item, and reports failures per item. Directory scans limit file counts and sizes and skip symbolic links; web requests do not follow redirects. Removing a source file does not take its document offline automatically. Confluence uses `{"id":"collaboration","kind":"confluence","url":"https://wiki.example.com/wiki","page_ids":["123"],"authorization_env":"EPISTEME_CONNECTOR_WIKI_AUTH"}`. The named environment variable holds the complete Authorization value and is read only by the server, never returned to the browser. Sync is serialized per source in each server process; page updates retain document identity. Scheduled sync is not provided.

Knowledge governance offers space, object, and Definition scoped subscriptions and in-app read receipts. Reads recheck current permissions and Definition scope. Model snapshots identify documents potentially affected by ontomap changes and allow re-extraction through the ingestion workflow; the executor needs access to all current passages and extraction records. With model coauthoring enabled, users can propose initial types, properties and relationships for an empty model from multiple documents, and propose and review sourced Definition, Metric View, Workflow, and Skill candidates. Confirmed proposals can export a JSON handoff with the proposal ID, reviewer and document/version/passage references. Export rechecks current evidence and read access. The corresponding capability workbench owns further editing and publication; exporting a reviewed proposal does not create or publish executable capabilities.

P2 acceptance was exercised in isolated local domains: directory sync created and then reused a stable document identity for a new immutable version; an unchanged file was deduplicated and a paused source rejected sync. Space subscriptions produced in-app notifications and read receipts. A synthetic schema proposal completed the human Praxis approval, appeared in the affected-document re-extraction plan, and cleared that plan after re-extraction. Restart reconciliation also exposed and repaired legacy approval workflows whose stored step projection was empty.

The empty-model proposal dependency-order logic is covered by server tests. End-to-end cold-start acceptance remains open: in a separately configured test domain, synthetic documents published with an embedding model, but the bootstrap request was rejected and a schema proposal request returned `KNOWLEDGE_MODEL_INVALID`. That deployment also served the P2 interface without the connector, notification, or re-extraction-plan API routes. Re-run these checks against a deployment with the current P2 server routes and a model that returns the required proposal structure. The P2 capability handoff remains an evidence-backed reviewed proposal for the corresponding capability workbench to edit and publish.

## Local acceptance

Use an isolated domain and synthetic documents. This script creates a space in the selected domain and checks drafts, publication, versions, deduplication, differences, three retrieval modes, expiry, and offline state; credentials come from the environment and are not written to files or logs.

```bash
EPISTEME_BASE_URL=http://127.0.0.1:3000 EPISTEME_TOKEN="$ACCEPTANCE_TOKEN" node scripts/episteme-acceptance.mjs
pnpm --filter @ontomato/workbench-server exec vitest run src/services/episteme/__tests__ --minWorkers=1 --maxWorkers=2
```

Install Poppler, LibreOffice, Tesseract, and language data before running real-format integration tests. Candidate and scope queries are capped at 10,000 rows and fail explicitly on truncation; large-scale capacity has not been verified. Use isolated demonstration types and identifier-restricted test Actions when verifying extensions so existing business objects are not changed.
