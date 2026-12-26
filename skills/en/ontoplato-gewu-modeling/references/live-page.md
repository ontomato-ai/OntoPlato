# Reads and continuation

Run node "<actual directory of SKILL.md>/scripts/modeling.mjs" with one of:

- overview / scope: check project, ontology, source IDs and physical tables.
- prescan '{"sourceIds":[3]}' / table '{"sourceId":3,"tableName":"orders","schema":"public"}': substitute actual IDs and physical names, schema optional. match takes sourceId and relationships. For special characters pass - and a quoted heredoc.
- model / mappings / coverage / checks / todos use the active ontology; stop these reads on no_ontology.
- connection-test '{"type":"postgresql","config":{...}}': read-only relational connectivity check; nothing is saved. Put the connector fields (host, port, database, schema, username, user, password, etc.) in config.
- datasource: only when the user explicitly asks to add a data source and supplies the connection details. Stdin takes one JSON object with only name, type, optional description, optional tags and config. Never pass project_id, ontologyId, user or approval flags. The example is only a format; substitute the real connector fields and user-supplied values, never guess credentials. After saving, verify the receipt and overview.
- knowledge / profile: `knowledge` reads saved knowledge assets (object, term, rule, relation, flow, interview_note) by kind, id or query. `profile` takes sourceId, tableName and optional schema/fields and returns low-cardinality enum values, top values and controlled-sample statistics without changing the source.
- knowledge-save: reads exactly one knowledge asset JSON from standard input and must be followed by readback. It saves objects (including attributes), relations, terms, rules, flows and interview minutes without writing the formal ontology. See ontoplato-gewu-knowledge for the full field contract.
- questions / question-save / question-paths / question-validate: read and save business questions, query deterministic directed entity support paths, and persist answerability validation. See ontoplato-gewu-questions.
- semantics / semantic-context / semantic-validate / semantic-save / semantic-delete / semantic-publish: maintain analytics terms/rules/metrics, check question coverage, review overlap/reference reports and publish. See ontoplato-gewu-semantics.
- quality-report / quality-findings / quality-investigate / quality-start / quality-identity / quality-finding: read reports/findings, run bounded investigations, start an independent quality run, configure business keys and mark finding disposition. See ontoplato-gewu-quality.
- documents / document-chunks / extraction-input / document-structure / document-candidates / structured-facts / mining-ledger: read document/chunk/structure/candidate/structured facts and mining ledger; knowledge-save-candidates saves candidates with evidence_refs; knowledge-finalize runs completion checks. See ontoplato-gewu-extraction.
- import-layout / import-file: read a workspace file (xlsx/xls/csv/tsv/sql); Excel may read a layout suggestion first, then import as a data source through native confirmation and readback. For arbitrary formats: Agent code emits Parquet/CSV/TSV plus a JSON manifest, then native import-tables (manifest_path or tables) streams the rows and returns per-table receipts; do not force complex files through XLSX. See ontoplato-gewu-import.

```sh
node "<directory>/scripts/modeling.mjs" datasource <<'GEWU_JSON'
{"name":"sales_warehouse","type":"postgresql","description":"Sales reporting database","config":{"name":"sales_warehouse","host":"192.0.2.10","port":5432,"database":"sales","schema":"public","username":"readonly_user","user":"readonly_user","password":"<user-supplied password>","charset":"utf8mb4","connect_timeout":30,"timeout":30}}
GEWU_JSON
```
- Local merges/removals: structure-preview first, then write with apply_operations, identical operations and expected_effect. Wait for platform confirmation as in SKILL.md. Never delete the whole model.
- write only for authorized, evidence-backed modeling. Format only; substitute actual data. Use null to create.

```sh
node "<directory>/scripts/modeling.mjs" write <<'GEWU_JSON'
{"ontologyId":currentNumberOrNull,"action":"batch_write","payload":{"objects":[completeObjects],"object_decisions":[decisions]}}
GEWU_JSON
```

Wait for native confirmation. Check the receipt, model and mappings. On resume reconcile identities and complete only missing work. Never replay uncertain writes or use a page or raw HTTP fallback. Only UI actions such as direct preview and removal review require page_action.