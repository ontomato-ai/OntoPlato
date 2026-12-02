# Business DB and Praxis Ledger `multiSource`

Business objects live in the business database, while Praxis Run/Step/Decision records live in `ledger_<domainId>`. OntoPlato reads both via `multiSource`; never write ledger rows back to the business database and never write cross-source JOIN DSL.

## Read-only ledger views

After domain provisioning, Praxis grants read access to 7 ledger views:

```text
workflow_run
workflow_case
assignment_request
step_run
approval_decision
model_decision
context_assembly
```

`workflow_case` uses the Run ID as its primary key `id`; `assignment_request` holds asynchronous assignment requests. Ontology class names must match view names with string primary key `id`. Praxis creates the schema and reader grant; it does not auto-create OntoPlato ontology classes.

## Save configuration

Verify domain provisioning first:

```bash
node <this-skill>/scripts/client.mjs domain-praxis-check <domainId>
```

Then save dual-source routing (`businessClasses` must already exist in the domain):

```bash
node <this-skill>/scripts/client.mjs praxis-multisource-save '{
  "business": {
    "label": "Business DB",
    "adapterType": "postgresql",
    "connection": {
      "url": "jdbc:postgresql://127.0.0.1:5432/business?currentSchema=public",
      "user": "data_agent",
      "password": "<business-db-password>"
    }
  },
  "ledger": {
    "label": "Praxis Ledger (read-only)",
    "adapterType": "postgresql",
    "connection": {
      "url": "jdbc:postgresql://127.0.0.1:5432/data_agent?currentSchema=ledger_<domainId>",
      "user": "ontopraxis_reader_<domainId>",
      "password": "<reader-password>"
    }
  },
  "businessClasses": ["leave_request", "employee"],
  "relationships": []
}'
```

The client routes `business` (`readOnly=false`) for business classes and `ledger` (`readOnly=true`) for all 7 Praxis views. Each class routes to exactly one source, and sources cannot nest `multi`. For a third source or custom class sets, use `node <this-skill>/scripts/client.mjs datasource-multi @multi-source.json` (payload requires `dataSources`, `classes`, and `relationships`; `forOntoMap` takes the ontology `className`, not the database table name, and `sourceId` must exist).

## Verification

```bash
node <this-skill>/scripts/client.mjs praxis-multisource-check
```

This checks `dataAdapter=multi`, writable `business`, read-only `ledger`, and that all 7 views route to `ledger` (flagging legacy 5-class deployments missing `workflow_case` and `assignment_request`).

After saving:
1. Restart `data-engine` so live adapter connections reload.
2. Query a business class, `workflow_run`, `workflow_case`, and `assignment_request` separately.
3. Correlate business record IDs with `workflow_run.acts_on_id` in two steps rather than a cross-source JOIN.

Operational notes:
- Saving validates the full ontomap against the new routing first and rejects without persisting on failure.
- **`ontopraxis_reader_<domainId>` credentials**: in multi-domain mode, Praxis automatically provisions this read-only database role during domain onboarding (or `ONTOPRAXIS_READER_ROLE`, default `ontopraxis_reader`, in single-domain mode) with `SELECT`-only grants on `ledger_<domainId>` views. This CLI neither creates nor retrieves database passwords—obtain the reader password from the deployment administrator or secret store before saving.
- A running `data-engine` holds adapter connections opened at startup, so saving `multiSource` **requires restarting `data-engine`** before new connections take effect (`praxis-multisource-check` verifies persisted configuration, not live reloaded connections).
- `readOnly=true` only skips namespace writes—real write protection comes from the PostgreSQL reader role granting `SELECT` only; JSON columns in ledger views are typically text so do not filter them as structured JSON; connection passwords may be masked on round-trip—never store real passwords in skills, logs, or reports.
