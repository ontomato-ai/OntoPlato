# Operations and receipts

## Connection and prerequisites

- Node.js 24+ (the bundled script uses Node built-ins only), a running OntoPlato + Praxis deployment, and a valid domain account.
- `<this-skill>` points to the skill directory. Run the examples from the workspace root. Commands such as `run` and `dsl` accept inline JSON or `@file.json`.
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

```bash
node <this-skill>/scripts/client.mjs me
node <this-skill>/scripts/client.mjs ping
node <this-skill>/scripts/client.mjs praxis-health
node <this-skill>/scripts/client.mjs my-actions
```

## Find tasks, workflows and executable Actions

```bash
node <this-skill>/scripts/client.mjs inbox                           # Praxis to-do items for me (sole to-do source, with workflow/node names & WorkItem coordinates)
node <this-skill>/scripts/client.mjs my-actions                      # Published Actions the principal can invoke standalone + full parameter schemas
node <this-skill>/scripts/client.mjs workflows "request 2-day leave" # Match ACTIVE Workflows, steps, roles, and Actions
node <this-skill>/scripts/client.mjs template <workflowId>           # Inspect the start node and inputs
node <this-skill>/scripts/client.mjs find "purchase" [className]     # Filter authorized Actions by keywords/class
node <this-skill>/scripts/client.mjs action <actionId>               # Full Action definition (parameters, types, enums, logic)
```

- `inbox` is the **sole source of truth** for "my to-do items", returning all Praxis items for the signed-in principal enriched with `workflowName`, `nodeName`, `requester`, `actsOn`, `runId`, and `workItemId`. Platform-generated "My Pending" MetricViews are for data Q&A and personal boards, not a to-do command source. `inbox` may return `kind="workItem"`, `kind="agentQuestion"`, and legacy fixed-step compatibility items; prefer every item containing `runId + workItemId`.
- `my-actions` returns the current user and standalone candidates with ID, name, description, status, approval mode, target and parameters. `find` filters these candidates by keyword and optional class name.
- **Never probe parameters by trial-running or `--dry-run`ing**: always read the real parameter schema from `my-actions` or `action <actionId>`.
- `workItemId` is neither the business-object ID nor the NodeInstance ID. Approval Action `run_id` still means the business-object ID.

## Execute a standalone Action

```bash
node <this-skill>/scripts/client.mjs run act_leave_start '{
  "title":"October Client Visit",
  "dept":"Engineering",
  "days":"2",
  "reason":"On-site support"
}'
```

- Calls multipart `/action/execute` with keys matching `function.parameters`; missing keys return `Missing parameter: <name>` (`null` is allowed; empty string and `0` are real values).
- For an Action with `TYPE_FILE` parameters, pass files attached in the Agent conversation with `--file <path>`. The file order follows the Action's declared file parameters:

```bash
node <this-skill>/scripts/client.mjs run action_id '{"space_id":"space-1","title":"Uploaded guide","idempotency_key":"upload-1"}' --file ../inputs/guide.md
```
- Authorization, data scope, and `submissionCriteria` are enforced server-side.
- **Actions belonging solely to `caseScoped` nodes of ACTIVE workflows return unauthorized on direct `run`**—handle them through Praxis `inbox` → WorkItem `decide-item`; never request role-level grants to bypass the WorkItem actor.
- Common rejections: out-of-turn (`preconditions are not met`), unauthorized (`notGranted`), out of scope (`Action.targetOutsideScope`), unpublished/frozen (`Action.notPublished` / `publishedIsFrozen`).

## Workflows and items

### Start and bind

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
4. Check the returned Run status. If the initiating user still needs to submit materials and the request covers that step, handle only the matching current item. Leave subsequent approvals to their assignees.

Binding and fact-table rules:

- Approval Actions take the **business object ID** as `run_id` (not the Praxis Run ID). When a creation Action returns `targetClass` and `run_id` (or `id`), Praxis binds `actsOn` automatically without manual `bind`. If it returns only `{"completed": true}` with no binding, report the broken workflow binding immediately instead of continuing.
- Never pre-insert pending promotion/grade target rows into historical fact tables (e.g., create a `tech_gwdj_apply` request first; only the final approval Action closes prior history and inserts the real `tech_gwdj` record).

Verify business object state using `dsl` with the standard ontology graph DSL (never SQL or ad-hoc JSON):

```bash
node <this-skill>/scripts/client.mjs dsl '{"problem":"read record","answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"x","class":"tech_duty","conditions":{"properties":{"field":"id","operator":"=","value":"td-1"}}}]}],"pattern_logic":"and"},"output":{"to_user":true,"fields":[{"as":"id","variable":"x","field":"id"},{"as":"current_step","variable":"x","field":"current_step"}],"limit":{"offset":0,"count":1}}}]}}'
```

### Handle an item and check progress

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
- For `agentQuestion`, read the question and options from `interaction`. Use `answer-item <runId> <workItemId> <message> [--option <n>]` to send an existing answer to the original session. Ask the user if the answer is missing.
- `decide/assign <stepId>` are legacy fixed-step compatibility routes. Whenever an inbox item has a `workItemId`, use `decide-item` / `assign-item`.
- When a subsequent `fixed` step belongs to a different acting principal than the current decider (for example, the Run `requester`), Praxis never impersonates that principal: it pauses the step in `waiting` with `assignedTo` set to that principal, surfacing it in both `run-status` and that principal's `inbox` (`decider="fixed"`) until they call `tick <runId>` with their own credential.
- `assign-item` obeys organization and reassignment rules. `--clear` remains available only on the legacy step route.
- Both `runs` and `run-status` return `status`, `templateVersion`, `error`, and `endedAt`. Requesters checking their own started runs can use `runs --mine` or `run-status <runId>`; when a workflow publishes a new version, is deactivated, or is deleted, in-progress runs are terminated by the platform with `status: "cancelled"` and a clear termination reason in `error` — report that reason directly to the requester.
- In `run-status`, inspect `status`, `error`, `nodes[].status` (`routing` means selector assignment is in flight), `workItems[].status/actor/performer/decision/output/error`, `transitions[]`, and `events[]`. Treat `steps[]` as compatibility projection only.
- A human node may declare a deadline. WorkItems closed by the system have `status: "timed_out"` and `output.outcome: "timed_out"`; they do not remain in `inbox` and cannot be decided. When checking progress, read `run-status` for that outcome and the current node reached through the timeout transition; do not try to decide or retry the expired item.

### Assignees and completion policies

- **`actor.expansion`** determines WorkItem generation: `none`, `actors`, `items`, or `outcomes`. Handle the exact `itemKey` / `outcomeKey`.
- **`dispatch=claim`** allows an eligible principal to claim an unassigned WorkItem; after assignment, only its actor may decide.
- **`selector.kind=rule|agent`** only chooses `assignedTo`. An Agent selector must pick from live candidates and return only `assignedTo/reason/evidence`.
- **`completionPolicy`** controls the node: `singleImmediate`, `all`, `any`, `quorum`, `percentage`, or `manual`. `any/quorum/percentage` may cancel remaining WorkItems on threshold completion.
- **`performer=agent` and `waiting_input`**: Agent nodes must use `requester`, `triggerExecutor`, `system`, or a declared principal (`{kind:"principal",id}`) as `executionIdentity` (publication rejects `actor`, `itemOwner`, and `outcomeOwner`). Missing input moves the WorkItem to `waiting_input` until the execution subject answers in the original Agent session or via `answer`.
- **`invocationMode=automatic`**: valid for Agent and fixed/service nodes that execute without a human decision.
  A human WorkItem that requires automatic actor invocation is rejected at runtime; never simulate it with tools.

## Errors and next steps

| Response | Meaning | Next step |
| --- | --- | --- |
| 401 `Unauthorized` / `A platform credential (tk or X-API-Key) is required` | Missing or expired platform credential | Re-run `login` or refresh `ONTOMATO_TK` / `ONTOMATO_API_KEY` |
| 403 `requested domain does not match` | Target domain mismatches signed-in user's domain | Use credentials belonging to a member of the target domain |
| 404 `Domain ... is not served by this Praxis process` | New domain auto-provisioning pending or failed | Wait/retry and ask admin to run `domain-praxis-check` and inspect logs; do not restart Praxis |
| 403 `The requester is X but the credential belongs to Y` | Payload principal mismatches credential | Act under your own account; never impersonate |
| 403 `Not eligible to decide` | WorkItem is not yours to decide | Inspect `inbox` / `item` and route to the WorkItem actor |
| 403 `Cannot reassign step ...` | WorkItem is assigned to someone else and caller lacks reassign rights | Contact current assignee, requester, or admin; do not snatch |
| 403 `notGranted` / `Action.targetOutsideScope` | The caller lacks permission or the target is out of scope | Report the refusal. For a workflow task, check the assignee in `inbox`. Do not add grants or retry automatically |
| 400 `Missing parameter: X` | Required Action parameter omitted | Check `action <actionId>` and supply all declared keys |
| 400 `preconditions are not met` | Not this step's turn or invalid business state | Inspect current node/status with `dsl` or `run-status` |
| `ValueError at program.py line N` | Action business validation rejected (custom error text masked by platform) | Read Action `logic` and inspect live state with `dsl` for duplicates or invalid values; do not retry blindly |
| 400 `Work item is X` / `Step is X, not waiting` | WorkItem is completed, cancelled, timed out, or not actionable | Check `run-status.workItems[]`; do not repeat the decision |
| 409 `duplicate key` | Scheduled trigger fired twice for the same slot | Treat as already triggered and inspect existing Run |
| `Cannot reach Praxis` | Product `/api/praxis` route unreachable | Check platform proxy and Praxis service; standalone pull Actions remain usable |
