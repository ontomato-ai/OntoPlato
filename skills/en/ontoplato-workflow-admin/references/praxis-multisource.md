# Business DB and Praxis Ledger `multiSource`

Business objects live in the business database, while Praxis Runs, NodeInstances, transitions, WorkItems, artifacts, Agent executions, and human decisions live in `ledger_<domainId>`. OntoPlato reads both via `multiSource`; never write ledger rows back to the business database and never write cross-source JOIN DSL.

## Read-only ledger views

After domain provisioning, Praxis grants read access to 13 ledger views:

```text
workflow_run
workflow_case
step_run
node_instance
node_transition
work_item
artifact
approval_decision
model_decision
context_assembly
assignment_request
agent_execution_request
agent_mailbox_item
```

`workflow_case` uses the Run ID as its primary key `id`; `node_instance/node_transition/work_item/artifact` form the Workflow v2 execution chain; `step_run/assignment_request` are fixed-step compatibility projections; `agent_execution_request/agent_mailbox_item` record Agent execution requests and pull-based mailbox items. All 13 are read-only views—authoritative writes are owned by Praxis's own migrations and ledger logic. Ontology class names must match view names with string primary key `id`. Praxis creates the schema and reader grant; it does not auto-create OntoPlato ontology classes.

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
      "user": "ontoplato",
      "password": "<business-db-password>"
    }
  },
  "ledger": {
    "builtin": true
  },
  "businessClasses": ["leave_request", "employee"],
  "relationships": []
}'
```

The client routes `business` (`readOnly=false`) for business classes and `ledger` (`readOnly=true`) for all 13 Praxis views. Each class routes to exactly one source, and sources cannot nest `multi`. With `ledger.builtin=true`, the client submits only `{"id":"ledger","builtin":true}` (without connection details or password) to `POST /businessConfig/useMultiDataSource`; the data engine resolves the current domain's read-only connection on the server through Praxis's internal admin channel, encrypts and persists it using the platform's secret codec, and masks the password (`******`) on every config read. The plaintext password never leaves the server and never appears in input JSON, responses, logs, or skill files.

For a third source or custom class sets, use `node <this-skill>/scripts/client.mjs datasource-multi @multi-source.json` (payload requires `dataSources`, `classes`, and `relationships`; `forOntoMap` takes the ontology `className`, not the database table name, and `sourceId` must exist). This `relationships` array only maps an ontology relationship to its source's physical relationship or edge name (`forOntoMap` / `realEdge`); it does not change the ontomap's `type`, `fromField/toField`, or `linkTable*`. Read `ontoplato-model-builder` `get-ontomap` as the source of truth for many-to-many definitions.

## Verification

```bash
node <this-skill>/scripts/client.mjs praxis-multisource-check
```

This checks `dataAdapter=multi`, that both sources use installed non-`multi` adapters, writable `business`, read-only `ledger`, that all 13 ledger views route to `ledger`, and that all 13 ontology classes and 21 Praxis ontology relationships are persisted (flagging legacy 5/7-class deployments missing the new v2 views).

After saving:
1. Query a business class to confirm it returns from `business`.
2. Query `workflow_run` to confirm it returns from `ledger`.
3. Query `node_instance/work_item/artifact` (Workflow v2 execution views) and `agent_execution_request/agent_mailbox_item` (Agent execution and mailbox views) to confirm they are readable.
4. Correlate business record IDs with `workflow_run.acts_on_id` in two steps rather than a cross-source JOIN.

Operational notes:
- Saving validates the full ontomap against the new routing first and rejects without persisting on failure.
- **`ontopraxis_reader_<domainId>` credentials**: in multi-domain mode, Praxis automatically provisions this read-only database role during domain onboarding (or `ONTOPRAXIS_READER_ROLE`, default `ontopraxis_reader`, in single-domain mode) with `SELECT`-only grants on `ledger_<domainId>` views. Use `ledger.builtin=true` so the data engine resolves and encrypts the reader credentials on the server (and masks them on read); only custom ledgers require caller-supplied connection details.
- No data-engine restart is required. Each query reads the current `business_config` row and builds the corresponding adapter, so the next query uses the saved multiSource routing.
- `readOnly=true` only skips namespace writes—real write protection comes from the PostgreSQL reader role granting `SELECT` only; JSON columns in ledger views are typically text so do not filter them as structured JSON; connection passwords may be masked on round-trip—never store real passwords in skills, logs, or reports.
