# Workflow definitions and step Actions

## Workflow Action constraints

An N-step workflow typically needs **N+1 Actions**: 1 initiation Action plus 1 handling Action per step. Authoring function packages and running the `save -> trial -> publish` / `retire` CLI all belong to `ontoplato-capability-builder` (`node <capability-builder>/scripts/capability.mjs action ...`). Workflow-specific Action contracts:

- Approval Actions must accept `run_id` (business object ID), `decision` (`approved` / `rejected`), and `comment`, updating business status, current node, and approver; encode "is it this step's turn?" in `submissionCriteria`.
- `approvalMode` accepts `auto | human | twoKeys`; `twoKeys` currently compiles to a standard `human` step (no dual-sign implementation).
- **Creation Action binding contract**: an initiation Action that inserts a new business object must omit `target` and must `print(json.dumps({...}, ensure_ascii=False))` returning `targetClass` and `run_id` (or `id`) so Praxis binds the new business object automatically; returning only `{"completed": true}` breaks downstream `$business.*` routing and approvals.
- **All declared parameters are required**: every entry in `function.parameters` is mandatory; `or default` in Python does not make a parameter optional. Human `decide` cannot supply ad-hoc parameters, so bind them via step inputs or omit them and generate values in code.
- **Separate application records from historical fact tables**: promotions or role-change approvals must never pre-insert pending target rows into historical fact tables (e.g., `tech_gwdj` holds only real current/past records). Store pending requests in a dedicated application class (e.g., `tech_gwdj_apply`) referenced by `runClassName`, bind rule routing to application fields (such as `$business.target_hj_dj`), and write the real historical record only in the final approval Action.
- **Calling Praxis inside an Action**: use the runtime-injected `praxis_*` helpers in `query_runtime`; never hardcode ports/URLs or declare `ONTOMATO_CALLER_TK` as a parameter or log it. Pass `candidate.principal` (typically `loginCode`) from `praxis_step_candidates()` for assignee parameters. Because sandbox trials carry the caller's live credential, Praxis calls can produce real side effects—query existing runs by business ID before retrying. Full helper contracts live in [Praxis Helpers in Actions](praxis-helpers.md).

## Fixed workflows

### `runContract`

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

### Runtime graph, grant projection, and `caseScoped`

`definition` is the canonical v2 graph executed by Praxis. `steps` is the current activation, role-grant, and management compatibility projection. New orchestration should write `definition` and keep a semantically aligned `steps` projection.

Core `TaskNode` fields:

- `performer`: `human | service | agent`
- `actor`: `expansion / multiplicity / eligible / dispatch / selector / timing`
- `agent`: required Agent ID, instruction, output mode, and timeout for `performer=agent`
- `executionIdentity`: real service or Agent identity
- `completionPolicy / joinPolicy / emptyPolicy`: fan-out and join behavior
- `authorization`: `roleCode / scope`
- `input / inputBindings / locked / caseScoped / wait / timeout`
- graph-level `startNode` and `transitions[]`; transition outcomes are `completed / approved / rejected / timed_out`, optionally with declarative `guard`

Human tasks can declare `timeout: {"afterSeconds": 300}`. When it expires, WorkItems receive the system outcome `timed_out`, the node follows its declared `timed_out` transition, and remaining unhandled items are cancelled. Timeout does not execute the human node's Action; handle any follow-up in nodes after the timeout transition. A timed node must declare at least one `outcome="timed_out"` transition; a decision submitted before expiry is not overwritten.

For “multiple people must complete the same thing”, read [multi-actor WorkItems](examples/multi-actor.md): `expansion` determines WorkItem generation, `completionPolicy` determines all/any/quorum behavior, and a selector only chooses one executor. Read [Workflow and Agent](examples/workflow-agent.md) for selector, performer, and waiting-input combinations.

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
  - Candidate resolution runs live under Praxis service authentication via `POST /internal/praxis/step-candidates` from the active workflow revision's node eligibility (`role`, `principal`, or `any`) and effective domain roles (including implicit `domain_member`) rather than `/workflow/grants`, so advancing a step never requires the operator to hold member-directory permission and `caseScoped=true` with `rule|agent` requires no extra ordinary role grant.
- **`inputBindings` and `locked`**: `inputBindings` populates Action parameters from Case `payload`; `locked` fields always read from the Case and cannot be overridden by callers. Runs auto-create a Case only for temporary workflows or workflows with at least one `caseScoped` step.
- **`invocationMode`**: only `manual` is executable today; `automatic` can save/compile but fails at runtime on human steps and is ignored on fixed steps.

## Case-based temporary workflows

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
