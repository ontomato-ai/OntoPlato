# Reads and continuation

Run node "<actual directory of SKILL.md>/scripts/modeling.mjs" with one of:

- overview / scope: check project, ontology, source IDs and physical tables.
- prescan '{"sourceIds":[3]}' / table '{"sourceId":3,"tableName":"orders","schema":"public"}': substitute actual IDs and physical names, schema optional. match takes sourceId and relationships. For special characters pass - and a quoted heredoc.
- model / mappings / coverage / checks / todos use the active ontology; stop these reads on no_ontology.
- write only for authorized, evidence-backed modeling. Format only; substitute actual data. Use null to create.

```sh
node "<directory>/scripts/modeling.mjs" write <<'GEWU_JSON'
{"projectId":projectNumber,"ontologyId":currentNumberOrNull,"action":"batch_write","payload":{"objects":[completeObjects],"object_decisions":[decisions]}}
GEWU_JSON
```

Wait for native confirmation. Check the receipt, model and mappings. On resume reconcile identities and complete only missing work. Never replay uncertain writes or use a page or raw HTTP fallback. Only UI actions such as direct preview and removal review require page_action.