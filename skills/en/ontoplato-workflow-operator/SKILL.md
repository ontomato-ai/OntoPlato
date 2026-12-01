---
name: ontoplato-workflow-operator
description: Act on your current OntoPlato/Praxis tasks as an ordinary operator—find permitted Actions or active workflow steps for a request, execute the current step once, verify the resulting state, or assemble a temporary workflow when needed.
compatibility: Requires Node.js 24 or newer and operator credentials (ONTOMATO_TK, ONTOMATO_API_KEY, or OA_DOMAIN/OA_CODE/OA_PASS).
---

# OntoPlato Workflow Operator

This skill does one job: **as the signed-in user, complete the single step currently assigned to you, or create a temporary workflow when no fixed process exists.**

It does not design company-wide fixed workflows or configure organizations, roles, and permissions; that belongs to `ontoplato-workflow-admin`.

---

## 0. Two Execution Paths & Routing Order

| | OntoPlato Pull (`run`) | Praxis Ledger (`inbox` → `decide`) |
| --- | --- | --- |
| Turn ownership | Action `submissionCriteria` | Run step status + `assignedTo`/`assignee` + directory |
| How to advance | Run the Action directly | Inspect `/inbox`, call `/steps/:id/decide` |
| Ledger | None (business object tracks state) | Full ledger (`workflow_run`, `step_run`, events) |

**Never both `run` and `decide` the same step.** If a step belongs to an ACTIVE Workflow / Praxis Run, always go through `inbox` → `decide`.

**Execute only the current step once.** Identify the single step currently belonging to you, execute it once, then stop, re-read the business object / Run status, and report. Never chain into subsequent steps even if you hold their permissions.

Routing order for any business request:
1. Run `workflows "<user request>"` first when the user asks to submit, recommend, approve, confirm, appoint, or promote.
2. If an ACTIVE Workflow matches, use Praxis:
   - Existing pending item: `inbox` / `pending` → `decide`;
   - New request: `template <workflowId>` → `start <workflowId>` → `decide` on the first human step.
3. Only fall back to standalone `run` when no ACTIVE Workflow matches or the user explicitly names a standalone Action.
4. Do not conclude "no permission" just because an Action is absent from `my-actions`: `caseScoped` steps intentionally omit role-wide Action grants and authorize per-Run at `decide` time.
5. If you cannot perform a task yourself, inspect your organization subtree via `org-graph` before stopping, and assemble a temporary Workflow (`temp-save`) only when published Actions exist and the caller is permitted to create/activate workflows.

---

## 1. Prerequisites & Authentication

Run all commands via `node <this-skill>/scripts/client.mjs <command>` (where `<this-skill>` is the directory this SKILL.md is in).

Provide credentials via environment variables (never hardcode passwords or tokens):
- Platform token (recommended): `OA_TOKEN` or `ONTOMATO_TK`
- API Key: `OA_API_KEY` or `ONTOMATO_API_KEY`
- Username + password: `OA_DOMAIN`, `OA_CODE`, `OA_PASS`

Verify identity and connectivity first:

```bash
node <this-skill>/scripts/client.mjs login
node <this-skill>/scripts/client.mjs me
node <this-skill>/scripts/client.mjs ping
node <this-skill>/scripts/client.mjs praxis-health
node <this-skill>/scripts/client.mjs my-actions
```

---

## 2. Discovering What You Can Do

```bash
node <this-skill>/scripts/client.mjs workflows "<natural language request>"
node <this-skill>/scripts/client.mjs org-graph
node <this-skill>/scripts/client.mjs find "request leave for two days" [className]
node <this-skill>/scripts/client.mjs action <actionId>
node <this-skill>/scripts/client.mjs template <workflowId>
node <this-skill>/scripts/client.mjs pending [limit] [--flow <workflowId>]
node <this-skill>/scripts/client.mjs inbox
```

- `pending` combines Praxis `inbox` with the workflow's generated "My Pending" MetricView, keeping only items truly actionable by you (`assignedTo === self`, or unassigned pool steps matching your role/candidate eligibility). `count` always follows Praxis inbox actionable items.
- `inbox` returns waiting steps with `runId`, `stepId`, `stepRef`, `assignee`, `assignedTo`, `capabilityRef`, `input`, and `waitingSince`.

---

## 3. Path A: Standalone OntoPlato Pull (`run`)

```bash
node <this-skill>/scripts/client.mjs run <actionId> '{"title":"Client visit","days":"2"}'
```

- Sends multipart `/action/execute`; parameter names match `function.parameters`.
- Authorization, scope, and `submissionCriteria` are enforced server-side.
- Actions used solely in `caseScoped` steps of ACTIVE workflows reject direct `run` calls with unauthorized; return to Praxis `inbox` → `decide`.

---

## 4. Path B: Praxis Ledger Operations

### Start a Run and Bind Target

```bash
node <this-skill>/scripts/client.mjs start <workflowId> '{"s1":{"title":"Client visit","days":"2"}}'
node <this-skill>/scripts/client.mjs start <workflowId> --no-auto
node <this-skill>/scripts/client.mjs tick <runId>
node <this-skill>/scripts/client.mjs bind <runId> <targetClass> <businessObjectId>
```

Creating Actions that return `targetClass` and `run_id` (or `id`) bind `actsOn` automatically. To inspect a business object afterwards, use standard OntoPlato graph DSL:

```bash
node <this-skill>/scripts/client.mjs dsl '{"problem":"read record","answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"x","class":"tech_duty","conditions":{"properties":{"field":"id","operator":"=","value":"td-1"}}}]}],"pattern_logic":"and"},"output":{"to_user":true,"fields":[{"as":"id","variable":"x","field":"id"},{"as":"current_step","variable":"x","field":"current_step"}],"limit":{"offset":0,"count":1}}}]}}'
```

### Decide, Assign, and Inspect Runs

```bash
node <this-skill>/scripts/client.mjs decide <stepId> approve "Approved"
node <this-skill>/scripts/client.mjs decide <stepId> reject "Missing documents"
node <this-skill>/scripts/client.mjs candidates <stepId>
node <this-skill>/scripts/client.mjs assign <stepId> <principal>
node <this-skill>/scripts/client.mjs assign <stepId> --clear
node <this-skill>/scripts/client.mjs runs [status]
node <this-skill>/scripts/client.mjs run-status <runId>
```

- `decide` sends `verdict` (`approve|reject`) under the current token's identity; only `status=waiting` human steps can be decided; rejections also execute the Action with `decision=rejected`.
- `assign` is only allowed for claiming an unassigned step or reassignment by the current assignee, Run requester, or a reassignment administrator.
- `candidates` returning `degraded=true` means no account directory is configured—not that the role has zero members.

---

## 5. Temporary Workflows and Cases

Temporary workflows use the standard DRAFT → ACTIVE → Run → deactivate → delete lifecycle:

```bash
node <this-skill>/scripts/client.mjs temp-save tmp.json [--draft] [--run '{"s1":{...}}']
node <this-skill>/scripts/client.mjs temp-clean <workflowId>
```

Always run `temp-clean <workflowId>` after a temporary workflow completes so stale `role × action` grants are revoked. `temp-clean` aborts if deactivation fails.

For Case-based temporary workflows:

```bash
node <this-skill>/scripts/client.mjs case-submit <runId> '{"cpu":2,"memory_mb":8192,"disk_mb":204800,"os":"linux"}'
node <this-skill>/scripts/client.mjs case-fill <runId> '{"host":"dev-02","ip":"192.0.2.12"}'
node <this-skill>/scripts/client.mjs tick <runId>
node <this-skill>/scripts/client.mjs case-close <runId>
```

---

## 6. Boundaries, `actorPolicy`, and Safety

- **No cross-source JOIN**: query business objects and Praxis ledger views in two steps.
- **Keep applications and history separate**: write pending promotions/changes to a request class and create effective history only after final approval.
- **`actorPolicy` handling**:
  - `none/manual`: role pool until pinned; once `assignedTo` is set, only that principal may act.
  - `rule/manual`: Praxis resolves `assignedTo` via MetricView before entering `waiting`; do not overwrite with `assign`.
  - `agent/manual`: Praxis AssignmentWorker invokes the configured agent with `variables` (`runId`, `stepId`, `actorPolicy`, `candidates`). When `variables.operation === "propose-workflow-assignment"`, return only the JSON proposal `{"assignedTo":"...","reason":"...","evidence":[...]}` chosen from `variables.candidates`—never call `assign`, `decide`, or `run`.
  - `invocationMode=automatic`: rejected by the runtime; do not emulate automatic execution manually.
- **Safety**: confirm before creating, deactivating, or deleting temporary workflows; never embed credentials in files or replies; never impersonate another user or abuse admin roles to push business steps.
