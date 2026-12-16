# Knowledge access and scenario scopes

Use personal, department and company-shared knowledge bases in Episteme to manage access, then select scenario scopes to limit the documents an Agent retrieves.

## Choose a knowledge base type

| Type | Read access by default | Contribution access by default |
| --- | --- | --- |
| Personal knowledge base | Creator | Creator |
| Department knowledge base | Members of the selected organization, optionally including descendants | The same organization members |
| Company-shared knowledge base | Current domain members | Creator and explicitly authorized contributors |
| Scenario scope | Creator and explicitly shared members | Creator and explicitly authorized contributors |

Company sharing is bounded by the current domain and does not cross domains. Users still need the platform's underlying application, operation and data-field permissions; sharing a knowledge base does not grant access to other business data.

1. In Episteme, click the plus beside the current knowledge-space selector.
2. Enter a name and select the type. For a department base, select an organization and optionally include descendants; for a scenario, select existing documents.
3. Optionally add members or organizations as readers, contributors or managers, then save.
4. Use the settings button beside the selector to change an existing base's access.

A user with knowledge-operation permission receives a personal knowledge base on first entry. It is the default destination when no other scope is specified. Uploads go to the selected physical knowledge base; scenario scopes do not directly store uploaded files.

## Inherited access and moving documents

Space access restrictions also constrain documents, versions, passages, relations and original-file reads. Direct ontology queries and known file URLs do not bypass them. Organization membership and sharing changes apply on subsequent requests without extraction or reindexing.

Readers can read, ask questions and submit feedback. Contributors can upload, edit and maintain content. Managers can also change space settings. The creator retains management access. Independent platform operation grants and existing row and field permissions continue to intersect with these restrictions.

To make personal material part of a department or company-shared base, choose the move operation in document details. Moving requires responsibility for the source document or management access to its source base, plus contribution access to the destination. The document and passages inherit destination access while original-file and version identities remain stable. Manual document relations in the original base are deactivated to avoid incorrect ownership links.

## Select a scenario for an Agent

1. Create a scenario scope and select the documents needed for the task. Up to 1,000 documents can be selected across readable physical bases.
2. Click the agent icon beside Episteme's knowledge-space selector, then select an editable agent and one or more knowledge scopes. Alternatively, use the knowledge-scope field in the Agent builder's data settings.
3. Save. New conversation turns freeze the selection in their run scope. Both knowledge tools and ordinary ontology queries enforce it.

An empty scope selection uses the executing user's existing readable bases. A configured selection takes the union of its scopes and intersects it with the executing user's source access. Scenarios reference documents without copying files or granting source access. Revoking source access, leaving an organization, or losing access to a scope makes the affected content unavailable. Unreadable or empty scenarios never fall back to searching every base.

Answers, articles, and passage feedback in a scenario can reference its selected source documents. They preserve the original document, version, and passage identifiers and inherit source labels. Saving still checks source access: unselected documents and documents whose access has been revoked cannot supply new evidence.

## Existing environments and verification

Existing bases preserve their previous data-policy behavior so upgrades do not silently change sharing. A manager can explicitly select a new type to enable inherited access; newly created bases default to personal. After updating, compile and start the backend, allow schema synchronization to complete, then verify signed-in pages and APIs.

Verify with at least two members: private documents cannot be read by another member, shared readers cannot edit, revocation removes access, organization changes take effect, scenarios exclude unselected documents, and file downloads and ordinary queries enforce the same boundary. Keyword retrieval can verify scope without sending materials to a model.
