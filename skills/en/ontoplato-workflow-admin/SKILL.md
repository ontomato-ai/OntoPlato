---
name: ontoplato-workflow-admin
description: "Domain-administrator workflow orchestration in OntoPlato: ontology facts, Actions, Workflow v2 nodes/transitions, Agent performers and selectors, multi-actor WorkItem completion policies, Cases, Praxis multiSource ledgers, HTTP/MQ triggers, and verification."
compatibility: Node.js 24+
---

# Workflow Admin

This skill covers **conceptual component maintenance and workflow orchestration** inside an OntoPlato domain: maintaining fact-layer and capability-layer assets, wiring workflow authorization boundaries, defining publishable fixed workflows or Case-based temporary workflows, configuring the Praxis `multiSource` ledger and task triggers, and verifying everything statically and dynamically.

- **Day-to-day execution, inbox handling, and approvals**: use `ontoplato-workflow-operator` (this skill does not execute routine business Actions).
- **Full permission administration** (org tree, members, positions, roles, three policy types, row/field permissions, API Keys, external identity sync): see `ontoplato-permission`; this skill covers only how workflow steps hook into roles and grants.
- **Action and MetricView function package authoring and the Action 3-step release lifecycle** (`# ontomato-python:2`, `save -> trial -> publish`): see the single authoritative specification in `ontoplato-capability-builder`.
- **Read the recipes first**: [Workflow and Agent](references/examples/workflow-agent.md), [Trigger ingress](references/examples/trigger-ingress.md), and [multi-actor WorkItems](references/examples/multi-actor.md). The main prompt keeps only the decision rules and entrypoints.

OntoPlato defines, publishes, and authorizes capabilities; Ontopraxis (Praxis) compiles an active Workflow into a frozen `RunTemplate`, maintains `Run → NodeInstance → WorkItem → NodeTransition` state, and drives WorkItem execution. Both sides must hold:

| Element | Role | Not |
| --- | --- | --- |
| `Workflow` + `definition` | **Runtime graph and publication unit**: nodes, transitions, actor expansion, and completion policies | Not a business fact class and not an Action |
| `steps` grant projection | Current activation projection used for `role × action` grants, role-member checks, and management-page compatibility | Not a second runtime graph |
| Node `capability` / `Action` | Executable write function; business eligibility lives on the Action | Not a workflow node |
| `authorization.roleCode` / compatibility `roleCode` | Authorization subject resolved against domain `roleName` | Not the final assignee |
| `runContract` | Field projection on the business run class (ID / current node / status / assignee) | Not a table DDL |

Core runtime rules:

- **Node performer decides execution**: `service` runs automatically as a service identity, `human` requires a person to complete a WorkItem, and `agent` requires an Agent to complete the WorkItem.
- **Actor expansion decides WorkItem count**: `actor.expansion` and `multiplicity` produce one person, all people, input rows, or upstream outcomes; `completionPolicy` then selects `singleImmediate / all / any / quorum / percentage / manual`.
- **Rule and Agent selectors only choose an executor**: a `performer:"human"` node remains human-completed even when its selector is an Agent. Use `performer:"agent"` plus `agent.id/instruction` only when the Agent performs the work.
- **Choose the execution identity by node type.** Human nodes use `actor`. Service and Agent nodes use `requester / triggerExecutor / system / {kind:"principal",id}`. To write back as the approver, configure the write-back action on the approval node.
- **Human WorkItem handling**: Praxis creates NodeInstances and WorkItems. Eligible principals claim or receive `available/assigned` items. `waiting_input` means an Agent is waiting for input from its execution subject.
- **Reassignment lock**: once a WorkItem is assigned, peers cannot snatch it; only the current assignee, Run `requester`, or an administrative role may reassign it.
- **Business preconditions stay on the Action**: Praxis manages ledger state and assignment; the Action's `submissionCriteria` still validates whether the business object is eligible.
- **Automatic domain provisioning**: when a domain is created, OntoPlato calls Praxis's internal provisioning endpoint to register the domain, create `ledger_<domainId>`, and hot-reload—never add per-domain environment variables or restart Praxis.

The workflow management UI currently offers **read-only view for existing workflows**; update workflow definitions through this skill's `wf-save` command rather than expecting UI editing.

---

## Connection and prerequisites

- Node.js 24+ (the bundled script uses Node built-ins only), a deployed OntoPlato instance, and a **domain administrator** account.
- **Object `CREATE` grant prerequisite**: saving new Actions and Workflows requires `ACTION` and `WORKFLOW` `CREATE` object grants on the caller's role (if `403 CREATE_FORBIDDEN` occurs, follow `ontoplato-permission` to grant them through `/permissions/policies` `postType=3` panel operations, paired with `ontoplato-page-operator` for user confirmation inside platform conversations).
- **Business store type & class naming prerequisite**: object class names must follow the naming rules of the domain's configured business database adapter (for example, when the domain's business store is `m3`, class names must conform to its `/...` path format; SQL-style table/class names require a relational business datasource).
- **`multiSource` reload boundary**: after saving `praxis-multisource-save` / `datasource-multi`, subsequent queries read the latest configuration; no data-engine restart is required. Use `ledger.builtin=true` for the built-in Praxis ledger so the data engine resolves and encrypts the `ontopraxis_reader_<domainId>` connection on the server on save (and masks it on read); custom ledgers still provide their own connection.
- Below, `<this-skill>` is the directory containing this `SKILL.md`. JSON arguments accept inline JSON (`{...}`), a file path (`file.json`), or `@file.json`. Every write command supports `--dry-run` (prints the request locally without logging in, hitting the network, or mutating state).
- Endpoint configuration (based on frontend base URL `ONTOMATO_URL` / `<envUrl>`, e.g., `http://host:3000`, falling back to `application.yml` in the current working directory or this skill directory):
  - `ONTOMATO_ONTOLOGY_URL` (or `OA_BASE`): data-engine endpoint, defaulting to `<envUrl>/api/data-query`;
  - `ONTOMATO_PRAXIS_URL` (or `PRAXIS_BASE`): Praxis endpoint, defaulting to `<envUrl>/api/praxis`;
  - `ONTOMATO_WORKBENCH_URL` (optional override): workbench root `<envUrl>` (the script appends `/api` automatically);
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

## 1. Conceptual component scope

This skill maintains **conceptual ontology assets outside the application layer** (fact layer, capability layer, and governance hooks). Applications, panels, projections, and product-layer agent definitions belong to `ontoplato-app-builder` and `ontoplato-agent-builder`.

| Layer | UI entrypoints |
| --- | --- |
| Fact | `/ontology/objects`, `/ontology/attributes`, `/ontology/relations`, `/ontology/knowledge`, `/ontology/visual-modeling` |
| Capability | `/ontology/assets/metrics`, `/ontology/assets/functions`, `/ontology/assets/actions`, `/ontology/assets/workflows`, `/ontology/assets/triggers`, `/ontology/skills` |
| Cross-layer read-only | `/ontology/assets/capability-map` |
| Governance | `/permissions/members`, `/permissions/roles`, `/permissions/policies`, `/permissions/organization` |

See [Conceptual Component Maintenance](references/concept-components.md) for object-type, attribute, relationship, and capability commands plus read-back checks. `relationship-create/update` maintains direct key-column relationships only and cannot declare `n:n`; use `ontoplato-model-builder` `get-ontomap` / `set-ontomap` for many-to-many relationships, preserving `type` and all three `linkTable*` fields. Write business knowledge through `ontoplato-knowledge-governance`.

---

## 2. Business DB + Praxis Ledger `multiSource`

OntoPlato's `multi` adapter routes business objects to the business database and Run / Case / NodeInstance / NodeTransition / WorkItem / Artifact / Agent execution / human decisions to the Praxis ledger schema `ledger_<domainId>`. Verify automatic domain provisioning before saving:

```bash
node <this-skill>/scripts/client.mjs domain-praxis-check <domainId>
node <this-skill>/scripts/client.mjs praxis-multisource-save @praxis-multisource.json
node <this-skill>/scripts/client.mjs praxis-multisource-check
```

See [Business DB and Praxis Ledger `multiSource`](references/praxis-multisource.md) for full payloads, all 13 read-only views, connection constraints, and cross-source verification. Key points:

- `business` is writable (`readOnly=false`); `ledger` must be `readOnly=true` and use the read-only database `reader` role.
- For the built-in Praxis ledger, declare only `{"builtin":true}`. The data engine resolves, encrypts, and stores the real JDBC URL, reader role, and password on the server on save (and masks secrets on read); never put them in the skill payload.
- The current Praxis ledger exposes **13 read-only views**: `workflow_run`, `workflow_case`, `step_run`, `node_instance`, `node_transition`, `work_item`, `artifact`, `approval_decision`, `model_decision`, `context_assembly`, `assignment_request`, `agent_execution_request`, and `agent_mailbox_item` (Workflow v2 execution chain: `node_instance/node_transition/work_item/artifact`; Agent execution & mailbox: `agent_execution_request/agent_mailbox_item`; do not use the legacy 5/7-view list).
- Each ontology class routes to exactly one source; no duplicate class names or nested `multi` sources. Cross-source JOINs are unsupported—query `workflow_run` by `acts_on_class` / `acts_on_id` first, then query the business object in a second step.
- No restart is required: subsequent queries, Actions, and DSL runs use the saved routing.

---

## 3. Hooking into permissions (details in `ontoplato-permission`)

Workflow steps connect to the platform permission model via roles and organizational scopes (for full org-tree, member, position, role, policy, row/field permission, API Key, and identity-sync configuration, see `ontoplato-permission`):

- **Three policy types (`PolicyTypes`)**:
  - `postType=1`: **Interface permission policy** — grants `READ` or `CHANGE` per owner-declared function group;
  - `postType=2`: **Business data policy** — configures row/field data permissions on domain classes (`fullData=1` grants full business data access);
  - `postType=3`: **Entry & object policy** — grants access to entrypoints and their associated panels, projections, components, agents, Actions, and metrics.
- **Role-to-step binding**: each step's `roleCode` must match an existing domain role (`roleName`) that has at least one effective member (assigned directly via `role-members` or via org grants `grant-save` targeting `organization`, `subtree`, or `position`). Use `roleType=0` for normal business roles; do not casually create admin roles (`roleType=1`).
- **Step `scope` and org alignment**: `self_organization`, `self_subtree`, and `self_descendants` require `runContract.orgField` and valid org-tree membership.
- If only an admin account exists during verification, temporarily add it to step roles (`role-members`) and revert immediately afterward.

---

## 4. Workflow Action constraints

An N-step workflow typically needs **N+1 Actions**: 1 initiation Action plus 1 handling Action per step.

Follow `ontoplato-capability-builder` for the `# ontomato-python:2` package contract, parameter schemas, and the **authoritative Action 3-step release lifecycle (`save -> trial -> publish`)**. Workflow-specific constraints:

- Each Action embeds a `function` (`operation: OPERATION_WRITE`, submitted via `function.files` with `# ontomato-python:2` on line 1 of `main.py`). Once `PUBLISHED`, the file bundle is frozen—create a new Action to change code.
- Approval Actions must accept `run_id` (business object ID), `decision` (`approved` / `rejected`), and `comment`, updating business status, current node, and approver; encode "is it this step's turn?" in `submissionCriteria`.
- `approvalMode` accepts `auto | human | twoKeys`; `twoKeys` currently compiles to a standard `human` step (no dual-sign implementation).
- **Creation Action binding contract**: an initiation Action that inserts a new business object must omit `target` (`target` triggers pre-execution readability/existence checks and is only for Actions updating or approving existing objects) and must `print(json.dumps({...}, ensure_ascii=False))` returning `targetClass` and `run_id` (or `id`) so Praxis binds the new business object automatically; returning only `{"completed": true}` breaks downstream `$business.*` routing and approvals.
- **All declared parameters are required**: every entry in `function.parameters` is mandatory; `or default` in Python does not make a parameter optional. Human `decide` cannot supply ad-hoc parameters, so bind them via step inputs or omit them and generate values in code.
- **Separate application records from historical fact tables**: promotions or role-change approvals must never pre-insert pending target rows into historical fact tables (e.g., `tech_gwdj` holds only real current/past records). Store pending requests in a dedicated application class (e.g., `tech_gwdj_apply`) referenced by `runClassName`, bind rule routing to application fields (such as `$business.target_hj_dj`), and write the real historical record only in the final approval Action.
- **Calling Praxis inside an Action**: use the runtime-injected `praxis_*` helpers in `query_runtime`; never hardcode ports/URLs or declare `ONTOMATO_CALLER_TK` as a parameter or log it. Pass `candidate.principal` (typically `loginCode`) from `praxis_step_candidates()` for assignee parameters. Because sandbox trials carry the caller's live token, Praxis calls can produce real side effects—query existing runs by business ID before retrying. Full helper contracts live in [Praxis Helpers in Actions](references/praxis-helpers.md).

CLI shortcuts for the Action 3-step loop (gates and rejection codes defined in `ontoplato-capability-builder`). Trial and publish prepare the code explanation automatically; if it cannot be generated, that step fails with the reason.

```bash
node <this-skill>/scripts/client.mjs actions
node <this-skill>/scripts/client.mjs action-save ./action.json                     # 1. Save draft (omit id on create)
node <this-skill>/scripts/client.mjs action-trial <actionId> @trial-payload.json   # 2. Sandbox trial (POST /action/trial)
node <this-skill>/scripts/client.mjs action-get <actionId>                         #    Verify trialStatus=passed
node <this-skill>/scripts/client.mjs action-publish <actionId>                     # 3. Publish (POST /action/setStatus)
node <this-skill>/scripts/client.mjs action-retire <actionId>                      # Retire to UNUSED (never delete)
```

---

## 5. Authoring fixed Workflows

### 5.1 Seven decisions to settle first

1. **Run object**: what business record represents one run (e.g., `leave_request`) → fact class + PK + fields.
2. **`runContract`**: field mapping for ID / current node / status / assignee on that class.
3. **Nodes and transitions**: which nodes exist, whether each performer is `service/human/agent`, and which outcomes/default branches are allowed.
4. **Step roles**: existing domain `roleName` values used as `roleCode`.
5. **Authorization scope (`scope`)**: `all`, `self_organization`, `self_subtree`, `self_descendants`, `initiated_by_self`, or `assigned_to_self`.
6. **Actor expansion and completion policy**: one person, all role members, any one, quorum, input rows, or upstream outcomes; decide separately whether `caseScoped` must lock execution to the current assignee.
7. **Submission requirements**: required initiation inputs versus server/script-computed fields.

### 5.2 `runContract`

```json
{
  "className": "leave_request",
  "idField": "id",
  "stepField": "current_node",
  "statusField": "status",
  "statusOpen": ["Pending"],
  "statusDone": ["Completed"],
  "statusRejected": ["Rejected"],
  "assigneeField": "assignee_id",
  "orgField": "dept",
  "initiatorField": "applicant_id",
  "candidateField": "candidate_ids",
  "workflowRefField": "workflow_id"
}
```

- `idField` defaults to `id`; omitting other fields disables those projections.
- `stepField` and `statusField` must be distinct attributes; `statusOpen` must be non-empty; open / done / rejected status sets must be disjoint; all declared fields are validated against the run class at activation.
- Declaring `runContract` auto-generates two published MetricViews ("My Pending" and "Record Detail") upon activation (auto-generation requires a configured Embedding model in the target domain; if missing or generation fails, `wf-activate` reports warnings in `activationNotes`, which is response-only and not persisted on subsequent reads).
- When multiple workflows share a run class, declare `workflowRefField` and have the initiation Action populate the workflow ID.
- `self_organization` / `self_subtree` / `self_descendants` require `orgField`; `initiated_by_self` requires `initiatorField`; `assigned_to_self` requires `assigneeField`.

### 5.3 Runtime graph, grant projection, and `caseScoped`

`definition` is the canonical v2 graph executed by Praxis. `steps` is the current activation, role-grant, and management compatibility projection. New orchestration should write `definition` and keep a semantically aligned `steps` projection.

Core `TaskNode` fields:

- `performer`: `human | service | agent`
- `actor`: `expansion / multiplicity / eligible / dispatch / selector / timing`
- `agent`: required Agent ID, instruction, output mode, and timeout for `performer=agent`
- `executionIdentity`: real service or Agent identity
- `completionPolicy / joinPolicy / emptyPolicy`: fan-out and join behavior
- `authorization`: `roleCode / scope`
- `input / inputBindings / locked / caseScoped / wait`
- graph-level `startNode` and `transitions[]`, optionally with declarative `guard`

For “multiple people must complete the same thing”, read [multi-actor WorkItems](references/examples/multi-actor.md): `expansion` determines WorkItem generation, `completionPolicy` determines all/any/quorum behavior, and a selector only chooses one executor. Read [Workflow and Agent](references/examples/workflow-agent.md) for selector, performer, and waiting-input combinations.

The `steps` block below is the current grant projection:

```json
{
  "name": "Leave Request",
  "description": "Company standard leave workflow",
  "runClassName": "leave_request",
  "runContract": { "...": "..." },
  "steps": [
    {
      "stepNo": 1,
      "name": "Submit Request",
      "roleCode": "DEPARTMENT_EMPLOYEE",
      "actionId": "act_leave_start",
      "actionType": "execute",
      "scope": "all",
      "description": "Applicant submits request"
    },
    {
      "stepNo": 2,
      "name": "Department Leader Approval",
      "roleCode": "DEPT_LEADER",
      "actionId": "act_leave_approve",
      "actionType": "approve",
      "scope": "self_subtree",
      "actorPolicy": { "mode": "none" },
      "invocationMode": "manual",
      "description": "Approve requests within department subtree"
    }
  ]
}
```

Current `WorkflowStep` projection fields: `stepNo`, `name`, `roleCode`, `actionId`, `actionType`, `scope`, `description`, `actorPolicy`, `invocationMode`, `inputBindings`, `locked`, `caseScoped`. Do not use `steps` alone to express v2 actor expansion, completion policies, transition guards, or Agent performers; those belong in `definition`.

- **Unique `name`**: step names must be non-empty and distinct within the workflow.
- **`roleCode` resolution**: blank `roleCode` fails on save; domain role existence resolves at **activation** (`The workflow names a role that does not exist in this domain: X`).
- **`actionType=approve`**: forces the step to be `human` even if the Action declares `auto`.
- **`scope`**: defines authorized data scope, not who currently owns the task.
- **Compatibility `actorPolicy` inside `steps`** projects how a `human` node chooses its final assignee; canonical `definition` uses `actor.eligible/dispatch/selector/timing`. Fixed service nodes do not execute through `actorPolicy`:
  - `mode: "none"`: role-pool self-claim.
  - `mode: "rule"`: requires `metricViewId` and `metricRevision`; `principalField` defaults to `principal`, and outputs may map via `valueMap` before validating against step candidates. Supports `parameterBindings` mapping frozen runtime context to MetricView parameters (`$run.id`, `$run.templateRef`, `$run.requester`, `$step.id`, `$step.ref`, `$step.roleCode`, `$business.className`, `$business.id`, `$business.<field>`, overriding static `parameters`; `$business.*` requires the Run to be bound to a business object first).
  - `mode: "agent"`: requires `agentId`, a **mandatory `executionPrincipalId`** (enabled domain member user ID or `loginCode`), and optional `instruction`. Praxis AssignmentWorker requests that member's internal API key and invokes the Agent asynchronously with `runId`, canonical `nodeId` or compatibility `stepId`, and `candidates`. The Agent must pick from `candidates` and return only `{"assignedTo":"...","reason":"...","evidence":[...]}`; AssignmentWorker then makes the NodeInstance actionable. The Agent never handles the WorkItem directly.
  - `actorPolicy.executionPrincipalId`: optional for `rule` (defaults to the current caller's credential) and required for `agent` (validated as an enabled domain member on activation, preparing that member's internal background API key). It governs only who runs the routing MetricView or Agent, not the final step assignee; there is no shared Praxis system principal.
- **`caseScoped=true` execution boundary (security contract)**:
  - Any node using WorkItem actor/assignee as its execution boundary **must set `caseScoped: true`**.
  - Activation writes **no** role-level `role × action` grant; the Action can only run with the Case execution credential issued by Praxis for the current Run, NodeInstance, and WorkItem actor, preventing same-role peers from bypassing that boundary.
  - If an Action appears only in `caseScoped` nodes of ACTIVE workflows, ordinary `/action/execute` returns unauthorized—**never "fix" this by adding a role-level grant**.
  - Candidate resolution runs live via `POST /workflow/candidates` from the active workflow revision's step `roleCode` and domain roles rather than `/workflow/grants`, so `caseScoped=true` with `rule|agent` no longer requires an extra ordinary role grant.
- **`inputBindings` and `locked`**: `inputBindings` populates Action parameters from Case `payload`; `locked` fields always read from the Case and cannot be overridden by callers. Runs auto-create a Case only for temporary workflows or workflows with at least one `caseScoped` step.
- **`invocationMode`**: only `manual` is executable today; `automatic` can save/compile but fails at runtime on human steps and is ignored on fixed steps.

### 5.4 Save draft, activate, deactivate, and delete

```bash
node <this-skill>/scripts/client.mjs wf-save @workflow.json
node <this-skill>/scripts/client.mjs wf-query <workflowId>
node <this-skill>/scripts/client.mjs wf-activate <workflowId>
node <this-skill>/scripts/client.mjs wf-deactivate <workflowId>   # Revokes version grants, keeps history
node <this-skill>/scripts/client.mjs wf-delete <workflowId>       # Draft or deactivated workflows only
```

- `wf-save` creates a `DRAFT` with **no grants**. Only `wf-activate` allocates a new version, freezes steps, writes grants, appends an `Activated` event, and generates the pending/detail MetricViews.
- **Never ignore `activationNotes`**: empty means both queries generated cleanly; non-empty flags a generation failure or warning that must be resolved.
- Re-activating unchanged steps bumps `version+1` and re-emits grants—never use it as a retry. To change an active workflow, edit the draft and activate again; deactivate before deleting.

### 5.5 Case-based temporary workflows

For ad-hoc workflows without a business fact class, Praxis `workflow_case` holds form state across steps:

```json
{
  "name": "TMP-VM-Request",
  "temporary": true,
  "runClassName": "workflow_case",
  "caseFormSchema": {
    "type": "object",
    "required": ["cpu", "memory_mb", "disk_mb", "os"],
    "properties": {
      "cpu": {"type": "integer", "minimum": 1},
      "memory_mb": {"type": "integer", "minimum": 1024},
      "disk_mb": {"type": "integer", "minimum": 10240},
      "os": {"type": "string", "enum": ["centos", "ubuntu", "redhat"]},
      "host": {"type": "string", "minLength": 1},
      "ip": {"type": "string", "minLength": 1}
    }
  },
  "steps": [
    {"stepNo": 1, "name": "Submit", "roleCode": "ENGINEER", "actionId": "act_expense_submit", "actionType": "execute", "caseScoped": true},
    {"stepNo": 2, "name": "Fulfill", "roleCode": "ENGINEER", "actionId": "act_vm_create", "actionType": "execute", "caseScoped": true,
     "inputBindings": {"cpu": "payload.cpu", "memory_mb": "payload.memory_mb", "disk_mb": "payload.disk_mb", "os": "payload.os"},
     "locked": ["cpu", "memory_mb", "disk_mb", "os"]}
  ]
}
```

- `temporary: true` + `runClassName: "workflow_case"` bypasses business fact class and `runContract` checks.
- `caseScoped: true` writes no global role grants; absence from `wf-grants` is expected.
- `caseFormSchema` supports only `type`, `required`, `enum`, `const`, `minimum`, `maximum`, `minLength`, and `maxLength`.
- `verify <workflowId>` accepts `temporary=true` in place of `runContract`; validate payload schema and locked bindings via `ontoplato-workflow-operator` (`case-submit` / `case-fill`). Clean up with `case-close`, then `wf-deactivate` + `wf-delete` (frozen Runs and Cases remain in the Praxis ledger).

---

## 6. Configuring task triggers

Task Triggers support schedules, manual invocation, and events. Scheduled Triggers run an agent with instructions (single path: `activation.kind="application"`, `id="agents"`, `formRevision="agents-v1"`, and `values` with `agentId` and `instruction`; never use `agentMailbox` for scheduled agent tasks), invoke other application capabilities, start Workflows, or execute Actions; event Triggers support HTTP, Kafka, RabbitMQ, ActiveMQ, and platform domain/Agent signals. Discover targets with `trigger-targets`, then read [Trigger ingress recipes](references/examples/trigger-ingress.md):

```bash
node <this-skill>/scripts/client.mjs trigger-targets
node <this-skill>/scripts/client.mjs trigger-create '{
  "title":"Daily 9am Inspection",
  "executorId":"<executorMemberId>",
  "content":{
    "source":{"kind":"schedule"},
    "activation":{
      "kind":"workflow",
      "id":"<workflowId>",
      "requester":"<businessRequester>",
      "inputs":{},
      "variables":{}
    }
  },
  "frequency":{"kind":"daily","time":"09:00"},
  "timeZone":"Asia/Shanghai",
  "notifyEmail":null
}'
node <this-skill>/scripts/client.mjs trigger-get <triggerId>
node <this-skill>/scripts/client.mjs trigger-status <triggerId> PUBLISHED <revision>
node <this-skill>/scripts/client.mjs trigger-run <triggerId>
node <this-skill>/scripts/client.mjs trigger-history <triggerId> [runId]
```

- `trigger-create` saves as pending review by default; add `--publish` to publish immediately. Authors acting as themselves on authorized targets may publish directly; specifying another `executorId` requires management change permission.
- Published, enabled, non-suspended Triggers fire on schedule or subscribed events. Scheduled/event invocation uses `executorId` (defaulting to creator) as the Trigger execution identity, while `activation.requester` preserves the business requester. Manual `trigger-run` uses the caller's identity.
- Event Triggers require `source.kind="event"` and `frequency.kind="event"`. `orderingKey` points into CloudEvent `data`; `maxConcurrency` limits active runs. HTTP events go to `/platform/triggers/{id}/events`; Kafka/RabbitMQ/ActiveMQ message values/bodies must be one complete CloudEvents 1.0 JSON object.
- Update via `trigger-update <triggerId> <json>` (with latest `revision`); delete via `trigger-delete <triggerId> <revision>`. Use `executionDetails.workflowRunId` from `trigger-history` to inspect the Workflow Run in Praxis.

---

## 7. Verification (mandatory)

### 7.1 Static verification

```bash
node <this-skill>/scripts/client.mjs verify <workflowId>
```

Checks include: `status=ACTIVE`, `version>=1`, a canonical `definition` with schema `ontomato.workflow.v2`, unique node IDs, a valid `startNode` and transition endpoints, valid `capability/performer/completionPolicy` on every node, `actor` on human nodes, `agent.id/instruction` on Agent nodes, valid `actor` expansion/multiplicity/dispatch/selector combinations (including `assign` for `actors` expansion), and a non-empty `steps` grant projection. When `runContract` is declared, both published generated MetricViews (`pending` and `detail`) for the active version must actually exist. The projection layer also verifies every step's `roleCode` has members, non-empty `actionId`, compatibility `invocationMode=manual`, and complete `actorPolicy` (`metricViewId/metricRevision` for `rule`, `agentId` and mandatory `executionPrincipalId` for `agent`). Fix every failure before dynamic testing.

### 7.2 Dynamic verification and domain provisioning check

Using **credentials of a member/administrator in that domain**, confirm Praxis auto-provisioning on new domains (`ok=true`; on 404 wait, retry, and check logs rather than editing env vars or restarting Praxis):

```bash
node <this-skill>/scripts/client.mjs domain-praxis-check <domainId>
```

Switch to `ontoplato-workflow-operator` using real step-role accounts to verify:

1. Initiation Action returns `targetClass` and `run_id` / `id`;
2. Use `run-status` to inspect `nodes[]`, `workItems[]`, and `transitions[]`; human work should use `POST /runs/:runId/work-items/:workItemId/decide`, Agent questions use `answer-item`, and paused fixed work resumes with the correct execution principal's `tick`;
3. **Mandatory negative cases**: repeat decision on the wrong WorkItem, unauthorized user (`notGranted`), non-assignee peer calling a `caseScoped` Action directly (unauthorized), and rejection (correct outcome and no continuation down the wrong branch);
4. For multi-actor nodes, exercise the actual `all`, `any`, or `quorum` policy and verify whether remaining WorkItems are cancelled or retained;
5. Verify Triggers with `trigger-run` and `trigger-history`; for HTTP/MQ also verify Trigger Run source, Workflow Run ID, and `variables.event`.

---

## 8. Command quick reference

| Command | Purpose |
| --- | --- |
| `login / me / me-full / ping` | Auth check and reachability |
| `domains / domain-create / domain-praxis-check [domainId]` | Domain management (`domain-create` requires explicit `adminPassword`) and Praxis check |
| `schema-overview / capability-map` | Ontology overview and conceptual capability map |
| `object-type-* / attribute-* / relationship-*` | Fact-layer object types, attributes, and relationships |
| `knowledge-search` | Search business knowledge (writes via `ontoplato-knowledge-governance`) |
| `metric-* / function-*` | MetricViews and Functions; first publish a MetricView with `metric-set-status <id> PUBLISHED [--access self\|domain\|policy:<policyId>]` (defaults to `self`; `policy:<policyId>` requires `authorization.policies.change`); later publications omit `--access` |
| `skills / skill-files / skill-import / skill-export / skill-delete` | Domain skill packages |
| `business-config / datasource-multi / praxis-multisource-save / praxis-multisource-check` | Business config and dual-source ledger routing |
| `subjects / users / org-* / member-* / position-* / grant-* / roles / role-* / posts / post-* / management-catalog / data-permission-*` | Governance shortcuts (full guide in `ontoplato-permission`) |
| `actions / action-get / action-save / action-trial / action-reexplain / action-publish / action-retire` | Action lifecycle shortcuts (authoritative rules in `ontoplato-capability-builder`) |
| `wf-save / wf-query / wf-activate / wf-deactivate / wf-delete / wf-grants / wf-access` | Workflow authoring, activation, and grants |
| `trigger-list / trigger-get / trigger-targets / trigger-create / trigger-update / trigger-status / trigger-run / trigger-history / trigger-delete` | Task triggers and run history |
| `verify <workflowId>` | Static workflow verification |

All write commands support `--dry-run`. This client intentionally omits `run`; execute business Actions via `ontoplato-workflow-operator`.

---

## 9. Hard constraints and safety rules

- **Never put real passwords, tokens, or API Keys into skill files, logs, or transcripts**; use environment variables. `datasource-multi` and `praxis-multisource-save` mask common secret fields in `--dry-run`, but treat live responses and logs as sensitive.
- Organizations, roles, grants, and workflows are **live domain data**: confirm before deleting, deactivating, or temporarily assigning roles, and clean up immediately after verification.
- Published `Action` code is frozen; `Workflow` drafts carry no grants until activated; active workflows must be deactivated before deletion.
- `domain-create` requires an explicit `adminPassword` (encrypted via the instance's login public key); the platform no longer ships a default password.
- Never bypass `caseScoped` or Case-only Action protection by adding direct role-level grants; execute only through `decide-item` on the current WorkItem as its assigned principal.
- Cross-source JOINs are unsupported; after saving `multiSource`, verify all 13 ledger views and 21 Praxis ontology relationships directly. Subsequent queries use the saved routing without a data-engine restart (Workflow v2 execution chain: `node_instance/node_transition/work_item/artifact`; Agent execution: `agent_execution_request/agent_mailbox_item`; do not use the legacy 5/7-view list).
