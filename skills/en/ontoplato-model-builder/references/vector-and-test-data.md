# Vector resources and object identity

OntoPlato stores resource files and embeddings; the object's `vector` column holds a JSON array string of resource references:

```json
[{"path": "...", "text": "...", "name": "..."}]
```

- `path`: stored resource path (required; used for retrieval, download, and deduplication).
- `text`: text content embedded for semantic search (required).
- `name`: original filename (optional; normalized by the platform to its trimmed basename and omitted when absent or blank—never store empty string or `null`).

Retrieval is scoped by domain/context, class name, and attribute name, and each resource binds to an object primary key. Prerequisites: the target object must already exist, the attribute must be declared as an enabled `vector` attribute, and the object primary key must be preserved verbatim.

Business-data ingestion or a published Action owns resource attachment, updates, and deletion in formal environments. Before deploying a hand-off package, confirm which ingestion job or published Action loads its evidence files. When using an Action, verify its object key, vector field, and parameters; submit uploads through its application form, or execute JSON-only Actions via `ontoplato-workflow-operator`. Read back the object's `vector` references and check downloads. Test environments can load vector resources through `import-test-data` below. When neither ingestion nor a published Action exists, hand the object keys, field, content, and files to the resource owner.

Before renaming a class, attribute, or primary key, confirm how existing resource references transition; after switching data sources, verify live retrieval and downloads.

## Test data

In a test environment or test domain, `import-test-data <file>.zip` loads objects, relationships, and vector resources in one call (`POST /api/data-query/testEnv/importData`). Zip layout:

```
- data.json          object and relationship rows
- files/             files referenced by vector attributes
```

```json
{
  "objDatas": [
    {
      "className": "/namespace/class1",
      "rows": [
        {
          "id": "c1",
          "attr1": "East",
          "photo": [
            {"path": "files/c1.jpg", "text": "A bright ward room", "name": "c1.jpg"}
          ]
        }
      ]
    }
  ],
  "relDatas": [
    {"relationName": "relation_type", "sourceObjId": "source_pk", "targetObjId": "target_pk"}
  ]
}
```

- `className` must be an existing class; each row includes only enabled attributes of that class and must carry a non-empty primary-key value unique within the file.
- `relationName` must be an existing relationship type, and both endpoint IDs must exist among the corresponding class rows in the same file.
- A `vector` attribute holds an array of `{"path", "text", "name"?}` objects: `path` points to an existing non-empty file under `files/` with a 1–16 character alphanumeric extension; `text` is non-empty and supplies the embedded content (callers provide audio/video transcripts); `name` is optional and preserves the original filename (omit when absent).
- Every class present in the file is **cleared first** (both objects and vector resources) before writing; classes absent from the file are untouched. If writing fails mid-way, prior clears/writes remain—fix the cause and re-import. Test environments only; never use on production data.
