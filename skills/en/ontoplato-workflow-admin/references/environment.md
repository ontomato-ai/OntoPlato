# Connection, domain setup and ledger routing

## Connection and prerequisites

- **Business store type & class naming prerequisite**: object class names must follow the naming rules of the domain's configured business database adapter (for example, when the domain's business store is `m3`, class names must conform to its `/...` path format; SQL-style table/class names require a relational business datasource).
- **`multiSource` reload boundary**: after saving `praxis-multisource-save` / `datasource-multi`, subsequent queries read the latest configuration; no data-engine restart is required. Use `ledger.builtin=true` for the built-in Praxis ledger so the data engine resolves and encrypts the `ontopraxis_reader_<domainId>` connection on the server on save (and masks it on read); custom ledgers still provide their own connection.
- Below, `<this-skill>` is the directory containing this `SKILL.md`. JSON arguments accept inline JSON (`{...}`), a file path (`file.json`), or `@file.json`. Every write command supports `--dry-run` (prints the request locally without logging in, hitting the network, or mutating state).
- Endpoint configuration (based on frontend base URL `ONTOMATO_URL` / `<envUrl>`, e.g., `http://host:3000`, falling back to `application.yml` in the current working directory or this skill directory):
  - `ONTOMATO_ONTOLOGY_URL` (or `OA_BASE`): data-engine endpoint, defaulting to `<envUrl>/api/data-query`;
  - `ONTOMATO_PRAXIS_URL` (or `PRAXIS_BASE`): Praxis endpoint, defaulting to `<envUrl>/api/praxis`;
  - `OA_AUTH` (only for username/password mode when overriding the SSO endpoint, e.g., `<envUrl>/api/data-query/sso`).
- Authentication (no default account; precedence: platform callback `ONTOMATO_EXECUTION_CALLBACK` > CLI flags `--token` / `--api-key` / `--user`+`--password` > env `ONTOMATO_API_KEY` > `ONTOMATO_TK` > `OA_CODE`+`OA_PASS`+`OA_DOMAIN` > `application.yml`):
  1. **OntoPlato API Key**: `ONTOMATO_API_KEY` (compatible with `OA_API_KEY`) or `--api-key <key>`;
  2. **Platform token**: `ONTOMATO_TK` (compatible with `OA_TOKEN`) or `--token <tk>`;
  3. **Username + password**: `OA_CODE` + `OA_PASS` + `OA_DOMAIN` or `--user` / `--password` / `--domain`.
- Inside platform Agent runs, the host injects callback endpoints and credentials automatically; outside the platform, configure environment variables or `application.yml` and run the exact same commands.

```bash
node <this-skill>/scripts/client.mjs ping
node <this-skill>/scripts/client.mjs me
node <this-skill>/scripts/client.mjs subjects
```

If `ping` fails, diagnose the environment before modifying any workflow definition.

---

## Business DB + Praxis Ledger `multiSource`

- **Automatic domain provisioning**: when a domain is created, OntoPlato calls Praxis's internal provisioning endpoint to register the domain, create `ledger_<domainId>`, and hot-reload—never add per-domain environment variables or restart Praxis.

For a new domain, wait for `domain-praxis-check` to return `ok=true` before connecting the ledger.

OntoPlato's `multi` adapter routes business objects to the business database and Run / Case / NodeInstance / NodeTransition / WorkItem / Artifact / Agent execution / human decisions to the Praxis ledger schema `ledger_<domainId>`.

```bash
node <this-skill>/scripts/client.mjs domain-praxis-check <domainId>
node <this-skill>/scripts/client.mjs praxis-multisource-save @praxis-multisource.json
node <this-skill>/scripts/client.mjs praxis-multisource-check
```

See [Business DB and Praxis Ledger `multiSource`](praxis-multisource.md) for full payloads, all 13 read-only views, connection constraints, and cross-source verification. Key points:

- `business` is writable (`readOnly=false`); `ledger` must be `readOnly=true` and use the read-only database `reader` role.
- For the built-in Praxis ledger, declare only `{"builtin":true}`. The data engine resolves, encrypts, and stores the real JDBC URL, reader role, and password on the server on save (and masks secrets on read); never put them in the skill payload.
- The current Praxis ledger exposes **13 read-only views**: `workflow_run`, `workflow_case`, `step_run`, `node_instance`, `node_transition`, `work_item`, `artifact`, `approval_decision`, `model_decision`, `context_assembly`, `assignment_request`, `agent_execution_request`, and `agent_mailbox_item` (Workflow v2 execution chain: `node_instance/node_transition/work_item/artifact`; Agent execution & mailbox: `agent_execution_request/agent_mailbox_item`; do not use the legacy 5/7-view list).
- Each ontology class routes to exactly one source; no duplicate class names or nested `multi` sources. Cross-source JOINs are unsupported—query `workflow_run` by `acts_on_class` / `acts_on_id` first, then query the business object in a second step.
- No restart is required: subsequent queries, Actions, and DSL runs use the saved routing.

- `domain-create` requires an explicit `adminPassword` (encrypted via the instance's login public key); the platform no longer ships a default password.
- Cross-source JOINs are unsupported; after saving `multiSource`, verify all 13 ledger views and 21 Praxis ontology relationships directly. Subsequent queries use the saved routing without a data-engine restart (Workflow v2 execution chain: `node_instance/node_transition/work_item/artifact`; Agent execution: `agent_execution_request/agent_mailbox_item`; do not use the legacy 5/7-view list).
