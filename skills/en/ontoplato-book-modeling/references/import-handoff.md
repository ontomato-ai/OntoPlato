# OntoPlato Mapping and Handoff Package

Read this reference when checking platform mappings on an initial sample, generating the `ontoplato/` handoff package, or handing off to `ontoplato-model-builder`.

Derive the ontomap, import files and evidence manifest from the same accepted schema and data as the final saved Excel. Check mappings on the initial sample; finalize the package after ontology acceptance. Later changes reopen affected checks.

## 1. 1:1 correspondence

| Excel content | Required correspondence in OntoPlato |
| --- | --- |
| Class sheets and instance rows | Same classes, record grain, ID sets and values. |
| Properties and definitions | Matching attributes/references, types, units, null meaning and interpretation rules. Preserve shared analytical methods in visible metadata. |
| Relationship map and reference values | Same predicates, endpoints, direction, multiplicity and instance links, including their qualifiers. |
| Evidence Passage | Same passage IDs, source locators and exact text; storage resources remain bound to those records. |
| Evidence Support | Same support IDs, exact targets/properties, passages, roles and qualifiers; all links remain navigable. |
| Analysis and uncertainty | Same conclusions, reasons, limits, attribution, methods and justified unknowns. |

Excel rows 1–3 become schema metadata; the relationship map becomes relationship definitions, not extra object rows. Presentation settings need no database equivalent. Declare physical-name, serialization and resource-storage conversions and decode them for comparison.

Any required structural adaptation must appear in the Excel class sheets, relationship map and guide before final export. Do not add runtime-only ontology classes/properties, omit accepted content or treat documented information loss as success. If no faithful mapping is available, identify the affected construct/questions and keep import readiness pending.

## 2. Names and identity

- Use safe ASCII snake_case physical identifiers and a project prefix for table names. Keep the recording language in display names and descriptions; follow the target adapter's confirmed identifier rules.
- Maintain one map from Excel classes/properties to physical names and display names. Apply it consistently to references and evidence target class/property fields.
- Every class has one stable, non-empty text primary key already present in Excel. Use the key declaration confirmed by `ontoplato-model-builder`; do not generate replacement IDs during import or derive them from row order.
- Physical renames require explicit mappings and migration checks; they do not by themselves change object identity.

## 3. Relationships and structural adaptations

Map every declared reference with its actual predicate, join fields, direction and multiplicity. For polymorphic targets, constrain joins by target class through a confirmed discriminator-aware or typed mapping; an ID match alone must not join the wrong class. Keep the complete Evidence Support class and its target identity.

If time, claimant or another qualifier varies per relationship occurrence, retain it on that scoped relationship record. Do not move it to a single field on the source object. Any required association classes or typed endpoint fields must already be represented in the final Excel.

When native inheritance or multi-value support is unavailable, adapt the workbook model using faithful class/relationship records or explicit membership discriminators. Preserve canonical identity and membership rules. Serialized lists are suitable only when display is sufficient and decoding is lossless; values needed for joins require queryable structure. Never create numbered columns such as `member_1`, `member_2`.

## 4. Evidence storage

- Excel retains the complete original text in the `vector`-typed content property. Storage references must not replace that text in Excel.
- Use the resource format confirmed by `ontoplato-model-builder`. Cover every non-empty passage or declared segment exactly once in the upload manifest, with its stable class/property/object binding. Preserve logical-passage links and segment order; reassembled text must match Excel and the source.
- Retain property-specific Evidence Support records independently of resource storage. Retrieval must follow target → support → passage, including multiple passages, contradictions and qualified claims.
- Upload, embedding configuration and retry handling belong to the deployment skill. Verify existing bindings before retries so references are not duplicated; a resource success message alone does not prove exact content or correct attribution.

## 5. Handoff package layout and bidirectional checks

Create `ontoplato/` beside the workbook:

| Artifact | Contents |
|---|---|
| `ontomap.draft.json` | Matching classes, attributes, metadata, primary keys and relationship definitions. |
| `ddl.sql` | Non-destructive table/index definitions for the confirmed adapter, matching the workbook classes and keys. |
| `import/<class>.csv` | One file per class with mapped headers, identical records and explicit lossless type/null/list encoding. |
| `upload-manifest.jsonl` | Exact evidence text and stable resource bindings, including any declared segments. |
| `import-map.md` | Name/type/storage mappings, readiness results and unresolved prerequisites. Keep repair history and detailed audits in the existing project review. |

Each line of `upload-manifest.jsonl` is one JSON object with the minimal field contract `resource_id`, `paragraph_id`, `path`, `sha256`, `media_type`, `target_class`, `target_record_id` (plus optional `segment_index` when split into declared segments), and `text` (exact verbatim passage text). Example:

```json
{"resource_id":"res_p001","paragraph_id":"p001","path":"evidence/p001.txt","sha256":"<hex>","media_type":"text/plain","target_class":"evidence_passage","target_record_id":"p001","text":"<exact passage>"}
```

- **Normative handbooks and synthetic smoke-test boundary**: when the source is a normative policy, specification, or handbook that contains no real operational ledger records, never fabricate rows presented as factual records from the book. Mark schema-level rule citations explicitly (for example `target_record_id: "*"`), and if synthetic smoke-test rows are included solely to verify the import pipeline, label them explicitly as non-factual test fixtures in both `import-map.md` and the guide, keeping them strictly separated from extracted records.

Read the saved Excel and package independently and reconcile them in both directions against a machine-verifiable checklist:

- **Schema parity**: identical class and attribute sets across Excel class sheets/headers, `ontomap.draft.json`, `ddl.sql`, and `import/<class>.csv` headers;
- **Key and reference integrity**: non-null unique primary keys per class, and every foreign-key or relationship endpoint resolves to an existing target record ID;
- **Lossless values and nulls**: bidirectional match on full ID sets, values, nulls, and decoded relationship links/qualifiers and support targets;
- **Manifest coverage**: `upload-manifest.jsonl` covers every non-empty passage or declared segment exactly once with zero duplicate bindings, and both file `sha256` and `text` match the workbook and original source.

Counts alone are insufficient; any unexplained addition, omission or value change blocks readiness.

## 6. Deployment verification boundary

Hand the package to `ontoplato-model-builder`; this skill does not execute deployment commands.

- The deployment skill must save the current domain definition and confirm the intended replacement scope before writing. A table prefix does not isolate a whole-domain ontomap replacement.
- After import, read back the actual model, records and evidence resources and repeat the Excel reconciliation above. Check model metadata as well as data, preserving shared methods and blank semantics.
- Execute the declared central questions through actual imported records and evidence. Include multiple supports and a meaningful unknown or conflicting claim when available. Verify returned values, supporting record IDs, attribution and time scope; a plausible answer alone is insufficient.
- Unresolved differences, unavailable readback or unsupported required questions keep deployment acceptance pending. Never place credentials or tokens in the workbook, guide or package.
