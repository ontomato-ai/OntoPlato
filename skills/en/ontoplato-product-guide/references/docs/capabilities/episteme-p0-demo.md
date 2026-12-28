# Demonstrate and accept every Episteme P0 requirement

Use this procedure to verify all 18 baseline P0 acceptance items for Ontology-enhanced knowledge base (16 numbered requirements plus Terms and the embedded Object knowledge block). Acceptance depends on observable results and traceable records, not on the existence of a page or a presenter declaring success.

## Start in the inquiry workspace

Episteme opens on a knowledge inquiry. Choose a knowledge space in the application column, then enter a complete business question. Numbered citations open the source passage or fact evidence. Documents, Document graph, Knowledge search, Object knowledge, Terms and Knowledge governance remain available from the column. A workspace fills the main area and folds the inquiry into a floating button at the lower right. Drag the button away from content you want to see; the browser remembers its position. Select it to open the inquiry at the bottom center of the workspace. Drag the handle at the top to move the inquiry; its position is remembered separately from the button. Folding it preserves the pending answer and draft. Moving between workspaces preserves the current inquiry and unsent draft; changing knowledge space clears the inquiry to avoid mixing scopes.

Question history loads existing readable records and can reopen an individual answer with its citations. Each question runs an independent retrieval; the visible sequence does not automatically supply cross-question context. The composer offers Automatic, Document evidence, Business facts and Documents and facts modes, with a separate version range when searching documents. Use the plus button beside the composer to upload documents, and **Document processing** at the bottom of the column to inspect background progress.

## Prerequisites and materials

- The instance entry is `<ONTOMATO_URL>/#/episteme` (default local address `http://127.0.0.1:3000/#/episteme`), with the Ontology-enhanced knowledge base package installed. The presenter needs the relevant domain read/write permissions; permission counterexamples use a separate unprivileged test account.
- Use a dedicated demonstration space and fictional business objects. Do not change actual users' grants or delete business tables or source files. Record metadata that must be restored when using an existing domain.
- Configure working embedding, extraction, and reranking models, Praxis, Poppler, Tesseract, and LibreOffice. A failed model call, empty OCR result, or failed workflow step is a failure; do not substitute prefilled results.
- The demonstration materials are in `artifacts/episteme-p0-demo/`: `formats/` contains 14 format fixtures, `versioned/pump-v1.md` and `pump-v2.md` exercise versions, and `manifest.json` records file hashes. All fixtures contain fictional content.
- `prior-integration-evidence.json` is a sanitized summary of earlier isolated-domain integration acceptance covering formats, lifecycle, ambiguity, permissions, MCP, and rebuilding. It is historical reference only and does not replace running the full suite against the target instance.
- Allow 45–60 minutes, excluding model and parsing latency. Prepare the business model below before the full demonstration; missing prerequisites cannot count as a pass.

Create the following demonstration types and relationship through the platform's normal modeling, publication, and object-write workflows:

| Object type | Fields or relationship | Demonstration data |
| --- | --- | --- |
| `fixture_pump` | Primary key `id`, name `name`, numeric `max_hours`, text `warranty_status` | `P-100` / Pump P-100 / null / `active`; `P-200` / Pump P-200 / null / `expired` |
| `fixture_site` | Primary key `id`, name `name` | `S-1` / Site S-1 |
| `pump_at_site` | Relationship from `fixture_pump` to `fixture_site` | Initially absent, to show that a document claim does not write a business relationship |
| Published business Definition | Object type `fixture_pump`, predicate `warranty_status = active`, no required parameters | Record its actual identifier; the expected scope contains only `P-100` |

Record actual space, document, version, passage, object, Definition, and run identifiers. Values such as `SPACE_ID` below are placeholders, not returned system identifiers.

## Quick demonstration with existing business data

In the current local domain, use **More actions → Synchronize ontology** to update Chinese names and business relationships; this does not add role grants. The nine knowledge classes have Chinese display names while retaining their stable technical identifiers.

In **Object knowledge**, select any existing business object type in the current domain, search by identifier, account, or name, and select a record. Upload a demonstration note mentioning that object identifier. After processing, click **Find related knowledge**, inspect its passage, and use **View source** to return to the original evidence. This reads existing objects and writes knowledge evidence without copying document claims into business attributes. Do not include actual personnel or sensitive business information in public demonstration materials.

This quick demonstration verifies the Chinese model, existing business associations, searchable dropdowns, and background processing; it does not replace the complete 18-item acceptance below.

## Document graph: explore global connections

In **Ontology-enhanced knowledge base → Document graph**, select a knowledge space to see documents the current user can read. Node colors represent document types. A line means both documents mention at least one confirmed, readable business object in their current effective versions. Repeated mentions count once; unconfirmed mentions, historical versions and unreadable objects do not create edges. Draft, offline or unconnected documents can still appear as isolated nodes.

- Search documents, filter by document type, or choose **All / Linked / Isolated** in the left explorer. Each row shows its number of connected documents.
- Select a document node or list row to see its neighbors on the right. **Only nearby documents** limits the graph to one or two hops.
- Select a line or a connected document, then choose a shared object to inspect both sources. **Open source** opens the exact version and passage; **Back to document graph** returns to the global view.
- Drag to pan and scroll to zoom; toolbar controls zoom and fit the graph. Double-click a node to open its document. Changing spaces or filters fits the whole graph in the center; zoom in to read labels in dense graphs.

A connection means shared mentions, not direct citations, causality or business facts. The canvas draws at most the strongest 5,000 edges and displays a notice when more exist; filter to narrow the scope. Documents remain searchable in the explorer. `POST /api/episteme/document-graph` accepts `space_id` and returns permission-filtered documents and object mention references without calling a model or changing business data.

The interaction draws on the global view, isolated-node filters and local neighborhoods in [Obsidian Graph view](https://obsidian.md/help/plugins/graph). Episteme grounds every edge in traceable object mentions.

## Station 1: Ingestion, formats, and source evidence

1. Open **Ontology-enhanced knowledge base → Documents → Upload documents**, select the dedicated space, and upload the 14 files from `formats/` in two batches of at most 10. Set type, owner, the `public` label, effective date, and review date; enable **Publish when processing completes**.
2. Verify that submission closes the dialog and reports background processing. Open **Document processing tasks** to inspect queueing, parsing, extraction, indexing, and publication. Navigate to Terms or another workbench page during processing; expect a completion or failure notification. The task list retains results, and clicking a completion notification opens the document. File transfer still takes time; parsing no longer blocks the page.
3. After processing completes, open PDF, DOC/DOCX, PPT/PPTX, XLS/XLSX, HTML, Markdown, TXT, image, and scanned PDF documents. Each must have genuinely parsed passages; a filename or upload-success message is insufficient.
4. Select an OCR passage in the Chinese image and scanned PDF. Compare text with the image and check page, location, and highlighting. Record recognition errors rather than treating text absent from the source as correct.
5. Select different passages and trace headings, text or table locations back to the source. When an Office layout cannot be matched reliably, inspect its structural path rather than requiring fabricated page coordinates.
6. Save versions, passage locations, and run references from `GET /api/episteme/documents/DOCUMENT_ID`. Inspect the four Praxis ingestion steps and real model inputs and outputs in the run evidence.

**Pass:** every format has nonempty evidence, metadata reads back correctly, selected evidence belongs to the source version, and execution is traceable. Covers F1.1, F1.4, F2.1, and F2.2.

## Station 2: L0, L1, terms, and property references

1. In **Terms → New term**, map the Chinese alias “一号泵” separately to `fixture_pump/P-100` and `fixture_pump/P-200`. Also create a type alias and a property alias targeting `fixture_pump.max_hours`. Reopen the rows to verify persistence.
2. Upload `versioned/pump-v1.md`. It explicitly mentions `P-100`, `S-1`, and operating hours. Inspect extracted mentions. The shared alias should enter **Pending review** when it has two candidates, rather than being assigned without evidence.
3. Resolve an ambiguous mention to object type `fixture_pump`, identifier `P-100`, and property reference `max_hours`; click **Confirm**. Also verify **Reject** on a separate proposal. Use another ambiguity fixture if necessary so one proposal is not used to prove both outcomes.
4. In **Pending review**, inspect the property claim `max_hours = 48` and relationship claim `P-100 → pump_at_site → S-1`, with passage and extraction-run references. Only published ontology properties and relationships may be used. Boundary verification must also reject an invalid predicate.
5. In **Object knowledge**, select the class corresponding to `fixture_pump`, then search by name or identifier and select `P-100`, then click **Find related knowledge**. Inspect passages, document claims, and passage references under `max_hours`; **View source** must return to the same evidence.
6. Open `P-100` in **Object browser** and verify the embedded related-knowledge block contains the same passage. The standalone Object knowledge page does not replace this embedding check.
7. Read the business object again: `max_hours` remains null and no business relationship was written automatically. The knowledge domain holds passage identifiers and document claims.

Pending review shows up to 20 items per page. Click an item to expand its editor; only one item is expanded at a time. Object candidates load when the object dropdown opens or a search term is entered. Unsubmitted selections remain when navigating away to another page and back. Confirming or rejecting an item removes it from the pending list.

**Pass:** terms persist, ambiguity is reviewed, L1 follows the ontology, property mounting uses references, business facts remain unchanged, and the embedded block works. Covers F3.1–F3.3, Terms, and the Object knowledge block. Missing objects or either claim type prevents this station from passing.

## Station 3: Retrieval and scope

1. Search the Chinese terms for inspection and the shared pump alias in **Knowledge search**, and open a result's source. Alias evidence must belong to the correctly confirmed object.
2. Call the shared search interface with `mode: keyword`, `vector`, and `hybrid`; save passage and version identifiers. Verify an actual model reranking call for hybrid search rather than checking only the default UI search.
3. Expand **Filters** and verify space, document type, lifecycle, version-creation dates, object identifier, and object type. Include documents in another space or type as negative examples.
4. Ingest distinct evidence for `P-200`, then enter the published Definition's actual identifier. Its active-warranty scope must return only `P-100` evidence. An empty-scope Definition must return no evidence instead of falling back to all documents.

Example body for `POST /api/episteme/search`; change `mode` for each path and add the real `definitionId` for the Definition case:

```json
{
  "space_id": "SPACE_ID",
  "query": "巡检",
  "mode": "hybrid",
  "state": "active",
  "object_type": "fixture_pump",
  "limit": 20
}
```

**Pass:** all three retrieval modes return valid evidence, alias/type/predicate constraints apply to actual results, and negative examples do not leak. Covers F4.1–F4.3. Graph expansion, fact injection, and generated answers are not P0 items in this acceptance.

## Station 4: Versions, deduplication, and lifecycle

1. Upload `pump-v1.md` as a new document with publication disabled. Default search must exclude the draft; selecting **Draft** must find it. Click **Publish version** in the reader and verify default retrieval finds it.
2. Choose **More actions → Upload new version** for that document and upload `pump-v2.md`. The document identifier stays the same, its version number increases, and the previous version remains readable.
3. In **Version comparison**, select V1 and inspect the weekly-to-daily change, the changed version marker, and the unchanged sentence assigning inspection review to the owner.
4. Upload identical V2 bytes again. Verify the hash matches and version, passage, and assertion counts do not increase. Separately verify that reusing an idempotency key for a different payload is rejected.
5. Search `episteme_v1_only` through the keyword API: no V1 passage may appear in default active results. `episteme_v2_only` must return current V2 evidence. Hybrid retrieval can find semantically related passages, so zero total hits is not its keyword-expiry criterion.
6. In **Edit details**, set a past review date and check **Review due only** and the owner reminder in Documents. Then set an expired effective-until date and confirm default active retrieval excludes it. Keep the effective-from date earlier than the effective-until date.
7. Restore validity, choose **More actions → Take offline**, and confirm default retrieval excludes the document while historical versions remain readable.

**Pass:** draft, active, superseded, offline, validity, and review states have evidence; immutable versions and deduplication hold. Covers F1.3, F6.1, and F6.2. Reading a historical version does not imply historical full-text retrieval.

## Station 5: API and MCP

Use normal sign-in or manually supplied demonstration credentials. Do not extract browser sessions or place credentials in reports, source code, or screenshots. Configure the MCP client for `<ONTOMATO_URL>/mcp/episteme` (default local address `http://127.0.0.1:3000/mcp/episteme`) with the platform's normal authentication.

1. Ingest a separate fixture through `POST /api/episteme/upload`, using multipart `files` and JSON `metadata`; expect HTTP 202 and inspect real document, version, and run identifiers, then poll `GET /api/episteme/ingestions?space_id=SPACE_ID` for a terminal state. Interface tests needing a synchronous result may use `?wait=true`; MCP ingestion remains synchronous.
2. Call `tools/list` as the authorized account, then execute each available tool below. Appearance in the list is not proof of successful execution.
3. Read `episteme://document/DOCUMENT_ID` and `episteme://passage/PASSAGE_ID`; compare their content with the UI evidence.
4. List and directly invoke tools as the unprivileged account. The list must be trimmed and unauthorized execution rejected.

| Tool | Action and expected result |
| --- | --- |
| `search_knowledge` | Use station 3 conditions; return readable evidence |
| `get_passage` | Supply actual passage `id`; return the correct text and location |
| `get_document` | Supply actual document `id`; return the correct document |
| `get_object_knowledge` | Supply `space_id`, `class_name`, and `object_id`; return related evidence |
| `resolve_term` | Supply `space_id` and `term`; return prepared term mappings |
| `ingest_document` | Upload Base64 file content; return real ingestion and run identifiers |
| `submit_feedback` | Submit feedback on a passage; verify success and a readable knowledge-domain record |

Example `ingest_document` input; replace `bytes` with the fixture's actual Base64 content:

```json
{
  "space_id": "SPACE_ID",
  "title": "MCP ingestion demo",
  "filename": "mcp-demo.md",
  "bytes": "BASE64_CONTENT",
  "document_type": "manual",
  "labels": ["public"],
  "activate": true,
  "idempotency_key": "DEMO_UNIQUE_REQUEST_KEY"
}
```

**Pass:** API and MCP genuinely ingest and read, resources trace to evidence, and both listing and execution enforce permissions. Covers F1.2, F5.1, and F5.2. Feedback submission belongs to F5.1; the complete P1 feedback-processing loop does not.

## Station 6: Permissions, model boundaries, and rebuilding

1. Apply a configured restricted label in the dedicated demonstration space and verify propagation to passages and assertions. An unauthorized account must not retrieve evidence or download its full source; hidden menus are insufficient.
2. For evidence barred from external use, verify both external MCP export and external model input are rejected. Never mark an actual external model as local to bypass this check.
3. In an allowed demonstration space, save fixed queries, returned passage/version sets, and the current active passage count.
4. As an administrator, call `POST /api/data-query/episteme/index/rebuild` with `{"space_id":"SPACE_ID"}`. The gateway forwards to the fact owner, requiring the `episteme.install` management permission. The result contains `passages` and `model`. This transaction replaces the space's derived index rows from facts without deleting documents, source files, or business objects.
5. Repeat queries with the same model. Compare evidence coverage and passage/version identifiers. Hybrid reranking can change ordering; identical ordering is not the sole criterion. Fact counts, source hashes, and business values must stay unchanged.

**Pass:** authorization and egress counterexamples are rejected, the full index is reconstructed, and facts and sources remain intact. Missing authorization, model access, or before/after records prevents a pass.

## Automated verification commands

Run from the repository root. The first two commands do not write business data. Java selects only Episteme tests, never an unfiltered database/model suite.

```bash
pnpm --filter @ontomato/workbench test:web src/episteme/__tests__
pnpm --filter @ontomato/workbench-server exec vitest run src/services/episteme/__tests__/passages.test.ts src/services/episteme/__tests__/search.test.ts src/services/episteme/__tests__/definition-scope.test.ts src/services/episteme/__tests__/version-diff.test.ts --minWorkers=1 --maxWorkers=2
./mvnw -B -ntp -pl packages/data-engine-core -am -Dtest=EpistemeGovernanceTest,EpistemeReadSecurityTest,EpistemeHttpBoundaryTest,EpistemeWorkflowTest -Dsurefire.failIfNoSpecifiedTests=false test
```

Install the real-format Python dependencies, Poppler, Tesseract, and LibreOffice first. `EPISTEME_FIXTURE_PYTHON` and `EPISTEME_PYTHON` may select configured interpreters:

```bash
pnpm --filter @ontomato/workbench-server exec vitest run src/services/episteme/__tests__/document-parser.integration.test.ts --minWorkers=1 --maxWorkers=1
```

After supplying a demonstration account's credential normally through `EPISTEME_TOKEN`, run the existing interface acceptance script. It creates a separate space and fixtures and retains results; do not target a production domain:

```bash
EPISTEME_BASE_URL=http://127.0.0.1:3000 node scripts/episteme-acceptance.mjs
```

This script covers only draft, publication, deduplication, version differences, three retrieval modes, expiry, and offline state. **It does not replace all 18 acceptance items.** Verify L0/L1, MCP, permissions, object embedding, and rebuilding separately at the stations above.

## Final acceptance record

Record this run's identifiers, evidence files or screenshots, and outcome for every item. Mark unexecuted items “not verified,” never “passed”; earlier integration summaries are historical evidence only.

| Requirement | Evidence required to pass | Station |
| --- | --- | --- |
| F1.1 Formats and batching | Nonempty passages for 14 fixtures and completed batch ingestion | 1 |
| F1.2 API/MCP ingestion | Actual calls and ingestion runs from both entrypoints | 5 |
| F1.3 Hash, idempotency, versions | No duplicate growth, conflicting-input rejection, stable document identity | 4 |
| F1.4 Metadata | Correct space, type, labels, owner, and validity readback | 1 |
| F2.1 Layout and OCR | Actual text, hierarchy, locations, and OCR comparisons | 1 |
| F2.2 Passages and locations | Passage-to-source-version identity and working location links | 1 |
| F3.1 Linking, aliases, ambiguity | Confident associations plus reviewed ambiguous proposals | 2 |
| F3.2 Ontology-constrained L1 | Property and relationship claims, run evidence, invalid-predicate rejection | 2, 6 |
| F3.3 Property passage references | Passage identifiers and unchanged business scalar values | 2 |
| F4.1 Keyword/vector/fusion/reranking | Three retrieval outputs and actual reranking evidence | 3 |
| F4.2 Alias/type/predicate scope | Alias hits, cross-type exclusions, Definition positive and empty cases | 3 |
| F4.3 Six filters | Positive and negative cases for each filter, not just controls | 3 |
| F5.1 Six MCP capabilities | Every tool invocation and both resource reads | 5 |
| F5.2 Capability and permission trimming | Two accounts' tool lists and unauthorized direct-call rejection | 5, 6 |
| F6.1 Immutable versions and differences | V1/V2 sources and changed/unchanged passage results | 4 |
| F6.2 Lifecycle | Draft, active, superseded, offline, validity, and review reminders | 4 |
| 4.7 Terms | Saved, queried, and applied object/type/property terms | 2, 3, 5 |
| 4.7 Embedded Object knowledge | Related block inside object details with shared evidence links | 2 |

Also record label propagation, unauthorized source rejection, egress denial, real Praxis runs, index rebuilding, and unchanged business facts. Declare “all P0 accepted” only when all 18 items and these cross-cutting constraints have evidence.

## Recovery and troubleshooting

Take demonstration documents offline afterward and restore recorded object values, dates, and labels. Revoke only grants created for dedicated test accounts. Use existing governed platform flows for cleanup; this guide supplies no database-deletion command for the current business domain.

- Model or parser failure: inspect the original ingestion run, repair dependencies, and retry; do not fill in a successful result manually.
- No ambiguous proposal: verify that the two terms target different readable objects, then trigger extraction with a new document version.
- No embedded block: verify the installed object-detail projection, current space, and caller permissions; the standalone page is not a substitute.
- Empty Definition results: verify publication and its business-object scope, then ensure scoped objects have current active evidence.
- Rebuild rejected: check administrator authorization and egress rules; do not bypass governance or directly write the index.

## Related documentation

- [Ontology-enhanced knowledge base interfaces](../reference/episteme-kernel.md)
- [Earlier P0 implementation and acceptance record](../../design/EPISTEME-P0.md)

## Edit source documents online

Install a compatible domain document editor component, configure the Workbench environment variable `EPISTEME_DOCUMENT_EDITORS` as a JSON map from domain IDs to component IDs, for example `{"example-domain":"domain-component:11111111-1111-4111-8111-111111111111"}`, and restart Workbench. The component must declare `documentFile`, `mode`, and `exportRequest` props and `document-status` and `document-exported` events. Its current revision is obtained through the authorized component reader; no deployment-specific ID is built into the platform. Install the component separately: its third-party editing engines are not bundled with the platform. Operators must review component and engine licensing and source availability requirements.

Contributors can select **Edit online** in the latest document version's details. The first release supports Markdown and TXT up to 2 MiB, and DOCX up to 10 MiB. Historical versions, offline documents, and other formats do not offer editing. Read-only citation views keep the existing preview.

**Save as new version** sends the complete file through parsing and indexing while retaining the active version. Publish the new version from its details when processing finishes. Saving rechecks permissions and checks the document revision, active version, and latest draft inside the version registration transaction to reject intervening updates. Old passage corrections are not reused for changed source text. Failed saves retain edits and allow downloading an exported copy. Leaving unsaved edits prompts for confirmation; server autosave and collaboration are not provided. Validate complex DOCX layouts with real documents. Large files such as a 48 MB document continue to use download, offline editing, and new-version upload.

Each Office-to-PDF conversion has a five-minute deadline, and complete parsing has a ten-minute deadline. A timeout is reported explicitly and does not establish file corruption; administrators can inspect parser service error codes and processing resources.
