# Knowledge space access and scenario scopes

Use personal, department and company-shared knowledge spaces in Episteme to manage access, then select scenario scopes to limit the documents an Agent retrieves.

## Choose a knowledge space type

| Type | Read access by default | Contribution access by default |
| --- | --- | --- |
| Personal knowledge space | Creator | Creator |
| Department knowledge space | Members of the selected organization, optionally including descendants | The same organization members |
| Company-shared knowledge space | Current domain members | Creator and explicitly authorized contributors |
| Scenario scope | Creator and explicitly shared members | Creator and explicitly authorized contributors |

Company sharing is bounded by the current domain and does not cross domains. Users still need the platform's underlying application, operation and data-field permissions; sharing a knowledge space does not grant access to other business data.

1. In Episteme, click the plus beside the current knowledge-space selector.
2. Enter a name and select the type. For a department space, select an organization and optionally include descendants; for a scenario, select existing documents.
3. Optionally add members or organizations as readers, contributors or managers, then save.
4. Use the settings button beside the selector to change an existing space's access.

A user with knowledge-operation permission receives a personal knowledge space on first entry. It is the default destination when no other scope is specified. Uploads go to the selected physical knowledge space; scenario scopes do not directly store uploaded files.

## Inherited access and moving documents

Space access restrictions also constrain documents, versions, passages, relations and original-file reads. Direct ontology queries and known file URLs do not bypass them. Organization membership and sharing changes apply on subsequent requests without extraction or reindexing.

Readers can read, ask questions and submit feedback. Contributors can upload, edit and maintain content. Managers can also change space settings. The creator retains management access. Independent platform operation grants and existing row and field permissions continue to intersect with these restrictions.

To make personal material part of a department or company-shared space, choose the move operation in document details. Moving requires responsibility for the source document or management access to its source space, plus contribution access to the destination. The document and passages inherit destination access while original-file and version identities remain stable. Manual document relations in the original space are deactivated to avoid incorrect ownership links.

## Select a scenario for an Agent

1. Create a scenario scope and select the documents needed for the task. Up to 1,000 documents can be selected across readable physical spaces.
2. Click the agent icon beside Episteme's knowledge-space selector, then select an editable agent and one or more knowledge scopes. Alternatively, use the knowledge-scope field in the Agent builder's data settings.
3. Save. New conversation turns freeze the selection in their run scope. Both knowledge tools and ordinary ontology queries enforce it.

An empty scope selection uses the executing user's existing readable spaces. A configured selection takes the union of its scopes and intersects it with the executing user's source access. Scenarios reference documents without copying files or granting source access. Revoking source access, leaving an organization, or losing access to a scope makes the affected content unavailable. Unreadable or empty scenarios never fall back to searching every space.

Answers, articles, and passage feedback in a scenario can reference its selected source documents. They preserve the original document, version, and passage identifiers and inherit source labels. Saving still checks source access: unselected documents and documents whose access has been revoked cannot supply new evidence.

## Add attribute knowledge from an Agent conversation

In a conversation, ask the Agent to link a knowledge document to an attribute on a specific business object instance. For example, Customer A's `profile` attribute links to Customer A's Markdown file, while Customer B's `profile` links to Customer B's file. When asked to record customer information, the Agent first identifies the instance, appends content to that instance's linked document, labels the section with the class, object identity and attribute, then publishes a new version. Bindings for different instances are isolated. Writing stops when the instance is unclear, no document is linked, or the document cannot be maintained.

The write uses the executing user's knowledge-space scope, document contribution permission, and version concurrency check. The Agent cannot write to a document excluded from the scenario or unavailable to the executing user.

## Existing environments and verification

Existing spaces preserve their previous data-policy behavior so upgrades do not silently change sharing. A manager can explicitly select a new type to enable inherited access; newly created spaces default to personal. After updating, compile and start the backend, allow schema synchronization to complete, then verify signed-in pages and APIs.

Verify with at least two members: private documents cannot be read by another member, shared readers cannot edit, revocation removes access, organization changes take effect, scenarios exclude unselected documents, and file downloads and ordinary queries enforce the same boundary. Keyword retrieval can verify scope without sending materials to a model.

## Preview spreadsheet sources

The source pane for XLSX and XLS documents displays worksheet cell data with a worksheet selector, row pagination and horizontal scrolling. Cells outside a spreadsheet's print area remain available. This preview displays values rather than reproducing merged cells, styles or print layout; download the original when you need its formatting. Previously imported documents use their stored extraction; reprocess them to refresh worksheet names.

## Opportunity field-history archives

An opportunity update Action can save confirmed changes to any of the 45 business fields as the current ontology value and append the old value, new value, field, time, operator and source to that opportunity's Markdown archive. Unchanged fields produce no event; clearing a value is recorded explicitly as unset. The path does not copy an entire chat. A new opportunity initializes its archive after the creation receipt is verified. An existing opportunity initializes on its first confirmed field change and prefers an already bound or uniquely confirmed opportunity archive.

Archive titles use `Opportunity archive - business code - object key.md`. Reuse retains a stable object identity in the document and an immutable unique opportunity-to-document mapping; the current version and source filename move to the standard title together. Multiple candidate documents, one document linked to multiple opportunities, insufficient access, or a mismatched write receipt stop automatic adoption or rebinding and require manual reconciliation. Similar names are not proof of identity.

Updating the ontology and publishing a Markdown version are not one database transaction. The update Action first stores an idempotent pending event, then saves and reads back the ontology value, and finally publishes a new Markdown version. An archive failure does not undo a confirmed current value. A worker retries the event a bounded number of times as the original operator while that operator remains an enabled member and still has current Action, row, field and knowledge-space access. Recovery does not require another edit. Unique archive ownership, stable event markers and version checks prevent duplicate documents and duplicate history. Receipts should distinguish “current value saved” from “history published” or “history pending”.

The path is disabled by default. It runs only when an operator explicitly configures the archive space and published create/update Actions for a domain. Empty configuration grants no write path. The callback additionally checks the invoking Action's opportunity write scope, object target, data-row access, complete detail-field access and knowledge-space contribution permission; it never writes as an administrator. Ordinary document queries, search and downloads intersect archive visibility with opportunity row access, so a shared knowledge space cannot widen access to opportunity archives.

An upgrade synchronizes the Episteme storage schema. First enable it in a test domain and verify page edits, Agent edits, creation, explicit clearing, concurrency, archive-failure recovery, existing unique-archive reuse, repeated events, and full-text/search/download behavior for an unauthorized member. Configure the production domain separately only after those tests pass.
