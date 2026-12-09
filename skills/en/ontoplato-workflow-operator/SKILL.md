---
name: ontoplato-workflow-operator
description: "Operate active to-do items and approvals in OntoPlato and Praxis as the signed-in principal: inspect Praxis inbox items (single source of to-do truth), advance one WorkItem via decide-item/assign-item/answer-item/case, discover and run standalone authorized Actions (my-actions/workflows/find/action/run), and manage temporary Case workflows."
compatibility: Node.js 24+
---

# Workflow Operator

This skill does one job: **as the currently signed-in principal, complete the single WorkItem currently assigned to you—or spin up and cleanly retire a one-off temporary workflow when needed.**

Designing fixed company workflows, maintaining conceptual components, and managing organizations, roles, or policies belong to `ontoplato-workflow-admin` and `ontoplato-permission`.

---

## Connection and prerequisites

- Node.js 24+ (the bundled script uses Node built-ins only), a running OntoPlato + Praxis deployment, and a valid domain account.
- Below, `<this-skill>` is the directory containing this `SKILL.md`. JSON arguments accept inline JSON (`{...}`), a file path (`file.json`), or `@file.json`. Every write command supports `--dry-run` (prints the outgoing request locally without logging in, hitting the network, or executing any Action).
- Endpoint configuration (based on frontend base URL `ONTOMATO_URL` / `<envUrl>`, e.g., `http://host:3000`, falling back to `application.yml` in the current working directory or this skill directory):
  - `ONTOMATO_ONTOLOGY_URL` (or `OA_BASE`): data-engine endpoint, defaulting to `<envUrl>/api/data-query`;
  - `ONTOMATO_PRAXIS_URL` (or `PRAXIS_BASE`): unified authenticated Praxis product entrypoint, defaulting to `<envUrl>/api/praxis` (the client automatically resolves `domainId` from the signed-in user; callers must hold credentials belonging to the target domain);
  - `OA_AUTH` (only when overriding the login endpoint in username/password mode).
- Authentication (no default account; precedence: platform callback `ONTOMATO_EXECUTION_CALLBACK` > CLI flags `--token` / `--api-key` / `--user`+`--password` > env `ONTOMATO_API_KEY` > `ONTOMATO_TK` > `OA_CODE`+`OA_PASS`+`OA_DOMAIN` > `application.yml`):
  1. **OntoPlato API Key**: `ONTOMATO_API_KEY` (compatible with `OA_API_KEY`) or `--api-key <key>` (works equally with a platform token for all OntoPlato and Praxis read and write operations);
  2. **Platform token**: `ONTOMATO_TK` (compatible with `OA_TOKEN`) or `--token <tk>`;
  3. **Username + password**: `OA_CODE` + `OA_PASS` + `OA_DOMAIN` or `--user` / `--password` / `--domain` (the client obtains a platform token via SSO login automatically).
  - **Praxis authentication contract**: every Praxis business read and write endpoint (`template`, `runs`, `inbox`, `work-items`, `candidates`, `start`, `tick`, `case`, etc.) requires a verified caller credential belonging to the target domain—either a **platform token** (`tk` / `Authorization: Bearer`) or an **OntoPlato API Key** (`X-API-Key`). `inbox` returns only the caller's own waiting items (querying another user returns 403).
- Inside platform Agent runs, the host injects callback endpoints and credentials automatically; outside the platform, configure environment variables or `application.yml` and run the exact same commands.
- `ONTOMATO_CALLER_TK` is injected internally by the data engine for `praxis_*` helpers inside Action runtimes; operators never configure or pass it as a parameter.
- Business objects and ledger views are routed via administrator-configured `multiSource`; Praxis exposes 13 read-only ledger views (Workflow v2 execution chain: `workflow_run/workflow_case/node_instance/node_transition/work_item/artifact`; Agent execution & mailbox: `agent_execution_request/agent_mailbox_item`; fixed-step compatibility projections: `step_run/assignment_request`). Operators only read ledger views, never write directly to ledger tables, and never alter adapters, schemas, or the 13 ledger class routes.

```bash
node <this-skill>/scripts/client.mjs me
node <this-skill>/scripts/client.mjs ping
node <this-skill>/scripts/client.mjs praxis-health
node <this-skill>/scripts/client.mjs my-actions
```

---

## 1. Two execution paths and routing order

The platform provides two distinct progression mechanisms:

| Aspect | Path A: OntoPlato pull Action (`run`) | Path B: Praxis ledger (`start` / `inbox` / WorkItem) |
| --- | --- | --- |
| Turn eligibility | Action's own `submissionCriteria` (status / node / assignee) | NodeInstance state + WorkItem actor/status + eligible/selector range |
| How to advance | Direct `run <actionId> <json>` | Find the current WorkItem via `inbox`, advance via `decide-item <runId> <workItemId> approve\|reject` |
| Ledger | None; state lives only on the business object | Full 13 read-only ledger views (Workflow v2 chain `workflow_run` / `workflow_case` / `node_instance` / `node_transition` / `work_item` / `artifact`, Agent execution `agent_execution_request` / `agent_mailbox_item`, fixed-step compatibility projections `step_run` / `assignment_request`, and audit events) |
| Best for | Standalone Actions outside any active Workflow | Fixed workflows, approvals, audit trails, rule/agent routing, Case workflows |

**Hard rules:**

- **Never both `run` and handle the same WorkItem**: if it belongs to a Praxis Run, always use `inbox` → WorkItem handling; calling `run` directly bypasses the ledger or double-executes the Action.
- **Execute one WorkItem per turn**: identify the single `workItemId` belonging to the current principal, execute it once, then stop, read back the business object or Run state, and report. **Never chain into subsequent nodes.**
- **Default routing order**:
  1. **Viewing to-dos or approving existing items**: run `inbox` first—Praxis WorkItems are the sole source of to-do truth, and `inbox` already attaches `workflowName`, `nodeName`, `requester`, and `actsOn`. Once you identify the target WorkItem, call `decide-item <runId> <workItemId> approve|reject [comment]` directly without querying "My Pending" MetricViews or running `workflows` first.
  2. **Starting a new workflow**: for new-initiation intents ("submit", "recommend", "apply", "appoint", "promote", etc.), run `workflows "<user request>"` first; whenever an ACTIVE Workflow matches, treat it as a fixed workflow on Praxis (`template` → `start` → handle the first returned WorkItem).
  3. Use `run` only when `workflows` has no match or the user explicitly names a standalone Action outside any ACTIVE Workflow.
  4. **Never treat absence from `my-actions` as "no permission"**: `caseScoped` nodes intentionally write no role-level global grant; authorization is issued per Run to the current WorkItem actor at decision time.
  5. When multiple Workflows match, pick the most specific match by workflow/step/Action name and current role; if still ambiguous, inspect candidate `template`s rather than guessing.
- **When you cannot execute a task yourself**: inspect your organizational subtree with `node <this-skill>/scripts/client.mjs org-graph` to view `units`, `members` with effective roles, `roles[].capabilities`, `roles[].canCreateWorkflow`, and `caseClass` / `caseApi`. Never retry unauthorized calls blindly; report the error to an administrator.

---

## 2. Identity, discovery, and task lists

```bash
node <this-skill>/scripts/client.mjs inbox                           # Praxis to-do items for me (sole to-do source, with workflow/node names & WorkItem coordinates)
node <this-skill>/scripts/client.mjs my-actions                      # Published Actions the principal can invoke standalone + full parameter schemas
node <this-skill>/scripts/client.mjs workflows "request 2-day leave" # Match ACTIVE Workflows, steps, roles, and Actions
node <this-skill>/scripts/client.mjs template <workflowId>           # Inspect frozen v2 nodes, transitions, and compatibility steps
node <this-skill>/scripts/client.mjs find "purchase" [className]     # Filter authorized Actions by keywords/class
node <this-skill>/scripts/client.mjs action <actionId>               # Full Action definition (parameters, types, enums, logic)
```

- `inbox` is the **sole source of truth** for "my to-do items", returning all Praxis items for the signed-in principal enriched with `workflowName`, `nodeName`, `requester`, `actsOn`, `runId`, and `workItemId`. Platform-generated "My Pending" MetricViews are for data Q&A and dashboards, not a to-do command source. `inbox` may return `kind="workItem"`, `kind="agentQuestion"`, and legacy fixed-step compatibility items; prefer every item containing `runId + workItemId`.
- `my-actions` aggregates published Actions granted via active workflows or direct grants (`source=process|direct`, workflow ID, version, and parameter specs). If the user holds no role, it explicitly reports `This subject holds no role in this domain.`
- **Never probe parameters by trial-running or `--dry-run`ing**: always read the real parameter schema from `my-actions` or `action <actionId>`.
- `workItemId` is neither the business-object ID nor the NodeInstance ID. Approval Action `run_id` still means the business-object ID.

---

## 3. Path A: OntoPlato pull execution (`run`)

```bash
node <this-skill>/scripts/client.mjs run act_leave_start '{
  "title":"October Client Visit",
  "dept":"Engineering",
  "days":"2",
  "reason":"On-site support"
}'
```

- Calls multipart `/action/execute` with keys matching `function.parameters`; missing keys return `Missing parameter: <name>` (`null` is allowed; empty string and `0` are real values).
- Authorization, data scope, and `submissionCriteria` are enforced server-side.
- **Actions belonging solely to `caseScoped` nodes of ACTIVE workflows return unauthorized on direct `run`**—handle them through Praxis `inbox` → WorkItem `decide-item`; never request role-level grants to bypass the WorkItem actor.
- Common rejections: out-of-turn (`preconditions are not met`), unauthorized (`notGranted`), out of scope (`Action.targetOutsideScope`), unpublished/frozen (`Action.notPublished` / `publishedIsFrozen`).

---

## 4. Path B: Praxis ledger execution

### 4.1 Starting a Run and binding a business object

```bash
node <this-skill>/scripts/client.mjs start <workflowId> '{"<firstNodeId>":{"title":"October Client Visit","days":"2"}}'
node <this-skill>/scripts/client.mjs start <workflowId> --no-auto
node <this-skill>/scripts/client.mjs tick <runId>
node <this-skill>/scripts/client.mjs bind <runId> leave_request <businessObjectId>
```

Standard initiation sequence for a fixed workflow:

1. `workflows "<user request>"` to identify the single most specific ACTIVE Workflow;
2. `template <workflowId>` to inspect `nodes[]` performer/actor/completionPolicy, `startNode`, and initial WorkItem generation;
3. Extract the start node's business inputs and run `start <workflowId> '{"<firstNodeId>":{...}}'` using `template.definition.startNode`; use compatibility refs such as `s1` only for legacy fixed-step templates (`requester` is derived from the caller's token; ticks immediately unless `--no-auto` is passed);
4. Handle the returned initial `workItemId`, then stop.

Binding and fact-table rules:

- Approval Actions take the **business object ID** as `run_id` (not the Praxis Run ID). When a creation Action returns `targetClass` and `run_id` (or `id`), Praxis binds `actsOn` automatically without manual `bind`. If it returns only `{"completed": true}` with no binding, report the broken workflow binding immediately instead of continuing.
- Never pre-insert pending promotion/grade target rows into historical fact tables (e.g., create a `tech_gwdj_apply` request first; only the final approval Action closes prior history and inserts the real `tech_gwdj` record).

Verify business object state using `dsl` with the standard ontology graph DSL (never SQL or ad-hoc JSON):

```bash
node <this-skill>/scripts/client.mjs dsl '{"problem":"read record","answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"x","class":"tech_duty","conditions":{"properties":{"field":"id","operator":"=","value":"td-1"}}}]}],"pattern_logic":"and"},"output":{"to_user":true,"fields":[{"as":"id","variable":"x","field":"id"},{"as":"current_step","variable":"x","field":"current_step"}],"limit":{"offset":0,"count":1}}}]}}'
```

### 4.2 WorkItem decisions, assignment, and Run inspection

```bash
node <this-skill>/scripts/client.mjs item <runId> <workItemId>
node <this-skill>/scripts/client.mjs decide-item <runId> <workItemId> approve "Approved"
node <this-skill>/scripts/client.mjs decide-item <runId> <workItemId> reject "Incomplete documentation"
node <this-skill>/scripts/client.mjs assign-item <runId> <workItemId> dept_leader1
node <this-skill>/scripts/client.mjs decide <stepId> approve "Legacy fixed step only"
node <this-skill>/scripts/client.mjs candidates <stepId>
node <this-skill>/scripts/client.mjs assign <stepId> dept_leader1
node <this-skill>/scripts/client.mjs runs [status] [--mine] [--workflow <workflowId>]
node <this-skill>/scripts/client.mjs run-status <runId>
```

- `decide-item` calls `POST /runs/:runId/work-items/:workItemId/decide`. `verdict` is `approve | reject`, and `decider` must match the verified caller. Approval and rejection both execute the node Action as the decider.
- `agentQuestion` WorkItems require the agent's question to be relayed to the user, then `answer-item <runId> <workItemId> <message>` resumes the same Agent session.
- `decide/assign <stepId>` are legacy fixed-step compatibility routes. Whenever an inbox item has a `workItemId`, use `decide-item` / `assign-item`.
- When a subsequent `fixed` step belongs to a different acting principal than the current decider (for example, the Run `requester`), Praxis never impersonates that principal: it pauses the step in `waiting` with `assignedTo` set to that principal, surfacing it in both `run-status` and that principal's `inbox` (`decider="fixed"`) until they call `tick <runId>` with their own credential.
- `assign-item` obeys organization and reassignment rules. `--clear` remains available only on the legacy step route.
- Both `runs` and `run-status` return `status`, `templateVersion`, `error`, and `endedAt`. Requesters checking their own started runs can use `runs --mine` or `run-status <runId>`; when a workflow publishes a new version, is deactivated, or is deleted, in-progress runs are terminated by the platform with `status: "cancelled"` and a clear termination reason in `error` — report that reason directly to the requester.
- In `run-status`, inspect `status`, `error`, `nodes[].status` (`routing` means selector assignment is in flight), `workItems[].status/actor/performer/decision/output/error`, `transitions[]`, and `events[]`. Treat `steps[]` as compatibility projection only.

### 4.3 Runtime handling of `actor`, selector, and `completionPolicy`

- **`actor.expansion`** determines WorkItem generation: `none`, `actors`, `items`, or `outcomes`. Handle the exact `itemKey` / `outcomeKey`.
- **`dispatch=claim`** allows an eligible principal to claim an unassigned WorkItem; after assignment, only its actor may decide.
- **`selector.kind=rule|agent`** only chooses `assignedTo`. An Agent selector must pick from live candidates and return only `assignedTo/reason/evidence`.
- **`completionPolicy`** controls the node: `singleImmediate`, `all`, `any`, `quorum`, `percentage`, or `manual`. `any/quorum/percentage` may cancel remaining WorkItems on threshold completion.
- **`performer=agent` and `waiting_input`**: Agent nodes must use `requester`, `triggerExecutor`, `system`, or a declared principal (`{kind:"principal",id}`) as `executionIdentity` (publication rejects `actor`, `itemOwner`, and `outcomeOwner`). Missing input moves the WorkItem to `waiting_input` until the execution subject answers in the original Agent session or via `answer`.
- **`invocationMode=automatic`**: valid for Agent and fixed/service nodes that execute without a human decision.
  A human WorkItem that requires automatic actor invocation is rejected at runtime; never simulate it with tools.

---

## 5. Case-based temporary workflows and cleanup

Temporary workflows are implemented through the lifecycle `DRAFT → ACTIVE → run → deactivate → delete`. **Always prefer `temporary: true` + `runClassName: "workflow_case"` + `caseScoped: true`** so no role-level global grant is written and only the current Case assignee can execute:

```bash
# Save and activate a temporary workflow (--draft keeps DRAFT; --run starts immediately; --no-auto skips initial tick)
node <this-skill>/scripts/client.mjs temp-save tmp.json --run '{}'

# Read, fill, and close the Case
node <this-skill>/scripts/client.mjs case <runId>
node <this-skill>/scripts/client.mjs case-submit <runId> '{"cpu":2,"memory_mb":8192,"disk_mb":204800,"os":"centos"}'
node <this-skill>/scripts/client.mjs case-fill <runId> '{"host":"dev-02","ip":"192.0.2.12"}'
node <this-skill>/scripts/client.mjs tick <runId>
node <this-skill>/scripts/client.mjs case-close <runId>

# Deactivate and delete the temporary workflow (frozen Runs and Cases remain in the Praxis ledger)
node <this-skill>/scripts/client.mjs temp-clean <workflowId>
```

- **`caseScoped: true` semantics**: activation writes **no role-level `role × action` global grant**; only the current WorkItem actor may execute through Praxis. Same-role peers are denied on direct `run`, `decide-item`, and legacy `decide`.
- Only `requester` may call `case-submit`; only `requester` or current `assignee` may call `case-fill` and `case-close`; `locked` fields always read from Case `payload` and cannot be overridden; closed Cases are immutable.
- `temp-save` requires workflow `CREATE` and `workflow.lifecycle.change` permissions; ask an administrator if missing.
- **Always run `temp-clean` when done**: it deactivates before deleting and aborts if deactivation fails so active runs are never orphaned. Legacy non-`caseScoped` temporary workflows leave active role grants behind until cleaned up.

---

## 6. Error semantics and next actions

| Response | Meaning | Next step |
| --- | --- | --- |
| 401 `Unauthorized` / `A platform credential (tk or X-API-Key) is required` | Missing or expired platform credential | Re-run `login` or refresh `ONTOMATO_TK` / `ONTOMATO_API_KEY` |
| 403 `requested domain does not match` | Target domain mismatches signed-in user's domain | Use credentials belonging to a member of the target domain |
| 404 `Domain ... is not served by this Praxis process` | New domain auto-provisioning pending or failed | Wait/retry and ask admin to run `domain-praxis-check` and inspect logs; do not restart Praxis |
| 403 `The requester is X but the credential belongs to Y` | Payload principal mismatches credential | Act under your own account; never impersonate |
| 403 `Not eligible to decide` | WorkItem is not yours to decide | Inspect `inbox` / `item` and route to the WorkItem actor |
| 403 `Cannot reassign step ...` | WorkItem is assigned to someone else and caller lacks reassign rights | Contact current assignee, requester, or admin; do not snatch |
| 403 `notGranted` / `Action.targetOutsideScope` | OntoPlato grant/scope denial (including direct call to a `caseScoped` Action) | For Action WorkItems use Praxis `inbox` → `decide-item`; use compatibility `decide` only for legacy fixed steps; otherwise ask admin for grants |
| 400 `Missing parameter: X` | Required Action parameter omitted | Check `action <actionId>` and supply all declared keys |
| 400 `preconditions are not met` | Not this step's turn or invalid business state | Inspect current node/status with `dsl` or `run-status` |
| `ValueError at program.py line N` | Action business validation rejected (custom error text masked by platform) | Read Action `logic` and inspect live state with `dsl` for duplicates or invalid values; do not retry blindly |
| 400 `Work item is X` / `Step is X, not waiting` | WorkItem is completed, cancelled, or not actionable | Check `run-status.workItems[]`; do not repeat the decision |
| 409 `duplicate key` | Scheduled trigger fired twice for the same slot | Treat as already triggered and inspect existing Run |
| `Cannot reach Praxis` | Product `/api/praxis` route unreachable | Check platform proxy and Praxis service; standalone pull Actions remain usable |

---

## 7. Command quick reference

| Command | Purpose |
| --- | --- |
| `login / me / me-full / ping / praxis-health` | Verify auth, full identity/permissions, and `/api/praxis` reachability |
| `org-graph / subjects / roles` | Organizational subtree & capabilities, domain subjects, roles |
| `my-actions / workflows [need] / find <need> [className] / action <actionId>` | Discover authorized Actions, match ACTIVE Workflows, inspect parameter schemas |
| `dsl <json\|@json>` | Run ontology graph DSL to inspect objects or verify row permissions |
| `run <actionId> <paramJson>` | Path A: pull-execute a standalone OntoPlato Action |
| `template <workflowId> / start <workflowId> [inputsJson] [--no-auto] / bind <runId> <targetClass> <targetId> / tick <runId>` | Path B: inspect template, start Run, bind business object, tick manually |
| `inbox / runs [status] / run-status <id> / item <runId> <workItemId>` | Praxis inbox (sole to-do entrypoint, with workflow/node names), Run state, and one WorkItem detail |
| `decide-item <runId> <workItemId> approve\|reject [comment] / assign-item <runId> <workItemId> <principal>` | Canonical WorkItem decision and assignment |
| `answer-item <runId> <workItemId> <message> [--option <n>]` | Answer Agent `waiting_input` |
| `candidates <stepId> / decide <stepId> / assign <stepId>` | Legacy fixed-step compatibility only |
| `case <runId> / case-submit <runId> <json> / case-fill <runId> <json> / case-close <runId>` | Read, submit, fill, and close temporary workflow Cases |
| `temp-save <json> [--draft] [--run <inputsJson>] [--no-auto] / temp-clean <workflowId>` | Create, activate, and clean up temporary Workflows |

---

## 8. Safety boundaries

- Never write passwords, tokens, or API Keys into files, logs, or transcripts; inject via environment variables.
- Never use an administrator account to impersonate business roles for "passing" a flow—approval records persist the acting principal permanently.
- Confirm scope before creating, deactivating, or deleting temporary workflows; all operations touch live domain data.
- Never bypass `caseScoped` boundaries or the Praxis ledger via ad-hoc role grants or direct object edits.
