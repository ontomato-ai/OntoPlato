---
name: ontoplato-workflow-admin
description: "Maintain OntoPlato domain conceptual components and publish fixed business workflows as a domain administrator: object types, attributes, relationships, business knowledge, metrics, functions, Actions, Workflows, task triggers, skills, capability map, organizations, roles, permissions, multiSource (business DB + Praxis ledger), activation grants, and end-to-end verification."
compatibility: Requires Node.js 24 or newer and domain administrator credentials (ONTOMATO_TK, ONTOMATO_API_KEY, or OA_DOMAIN/OA_CODE/OA_PASS).
---

# OntoPlato Workflow Admin

This skill owns **domain conceptual component maintenance and fixed-workflow delivery**: maintain the fact layer, capability layer, and governance layer, define a fixed business workflow with role grants, activate it, and verify that it runs end to end.

It does not start daily runs or handle day-to-day approvals; that belongs to `ontoplato-workflow-operator`.

OntoPlato owns definitions, publication, and grants; Ontopraxis compiles an active Workflow into a frozen RunTemplate, maintains Run/Step state, and drives fixed steps. Both sides must agree:

| Concept | Role | Not |
| --- | --- | --- |
| `Workflow` + steps | **Definition & grant release unit**: Praxis compiles a RunTemplate from the active revision, and OntoPlato writes `role × action` grants | Not a business fact class or an Action |
| Step `Action` | Executable Python logic; owns who can run it and when (`submissionCriteria`) | Not a workflow node |
| Step `roleCode` | Grant subject resolved to a domain role at activation | Not a person's name |
| `runContract` | Field projection on the business run class (`id`/`step`/`status`/`assignee`) | Not a DB table schema |

Runtime rules:

- **Fixed steps**: Praxis automatically invokes the OntoPlato Action under the Run requester's identity.
- **Human steps**: Praxis creates the Run/Step and waits. `actorPolicy.mode=none` stays a role pool; `rule` or `agent` resolves a specific assignee before entering `waiting`.
- **Reassignment**: Once pinned, only the current assignee, Run requester, or an administrator with reassignment privilege may reassign a step.
- **Business preconditions remain in Actions**: Praxis manages the run ledger and assignee; the Action's `submissionCriteria` checks whether the business object is actually ready.
- **Automatic domain provisioning**: New domains automatically call Praxis internal provisioning to create `ledger_<domainId>` and hot-reload; never add per-domain env vars or restart Praxis.

The Workflow UI currently opens existing workflows read-only; edit definitions with `wf-save` via this skill's CLI.

---

## 0.1 Conceptual Component Scope

Non-application conceptual components cover fact-layer classes/attributes/relationships/knowledge/visual-modeling, capability-layer metrics/functions/actions/workflows/triggers/skills, capability-map verification, and governance-layer members/roles/policies/organization. Applications, panels, projections, and agent definitions are managed outside this skill.

See [Conceptual component maintenance](references/concept-components.md) for commands, fields, and read-back verification order. Business knowledge writes go through `ontoplato-knowledge-governance`.

---

## 0. Permission & Organization Model

- One organization tree per domain (`sys_org_unit`, single root).
- Memberships (`sys_org_membership`), positions (`sys_org_position` with `assigneeIds`), and organization grants (`sys_org_role_grant` binding `recipient` = `organization|subtree|position`, `roles`, and `scopes`).
- Roles (`sys_role`) link members (`sys_role_user_rlt`) and policies (`sys_role_post_rlt`).
- Permission policies (`sys_post`): management operations (`postType=1`), business data row/field rules (`postType=2`), and entry/object grants (`postType=3`).

---

## 1. Prerequisites & Authentication

Run all commands via `node <this-skill>/scripts/client.mjs <command>` (where `<this-skill>` is the directory this SKILL.md is in).

Environment variables (endpoints auto-detected inside the platform, or set `OA_BASE` / `ONTOMATO_ONTOLOGY_URL`, `OA_AUTH`, `OA_PRAXIS`):
1. Platform token (recommended): `OA_TOKEN` or `ONTOMATO_TK`
2. API Key: `OA_API_KEY` or `ONTOMATO_API_KEY`
3. Username + password: `OA_DOMAIN`, `OA_CODE`, `OA_PASS` (never embed passwords in files or conversation output)

---

## 2. Stage 0: Verify Connectivity & Multi-Source

```bash
node <this-skill>/scripts/client.mjs login
node <this-skill>/scripts/client.mjs ping
node <this-skill>/scripts/client.mjs me
node <this-skill>/scripts/client.mjs subjects
```

### 2.1 Business DB + Praxis Ledger `multiSource`

Configure dual-source routing (`business` writable + `ledger` read-only with all 7 Praxis views: `workflow_run`, `workflow_case`, `assignment_request`, `step_run`, `approval_decision`, `model_decision`, `context_assembly`). See [Praxis multiSource guide](references/praxis-multisource.md):

```bash
node <this-skill>/scripts/client.mjs domain-praxis-check <domainId>
node <this-skill>/scripts/client.mjs praxis-multisource-save @praxis-multisource.json
node <this-skill>/scripts/client.mjs praxis-multisource-check
```

Remember: restart `data-engine` after saving `multiSource` so running adapters reload, and never write cross-source JOIN DSL.

---

## 3. Stage 1: Organizations, Members, Positions, Roles & Policies

Inspect current state:
```bash
node <this-skill>/scripts/client.mjs org-tree
node <this-skill>/scripts/client.mjs roles
node <this-skill>/scripts/client.mjs subjects
node <this-skill>/scripts/client.mjs posts
node <this-skill>/scripts/client.mjs management-catalog
```

Manage units, memberships, positions, roles, policies, and org grants:
```bash
node <this-skill>/scripts/client.mjs org-unit-save '{"name":"Headquarters","description":"Root unit"}'
node <this-skill>/scripts/client.mjs org-unit-save '{"parentId":"<rootId>","name":"Engineering"}'
node <this-skill>/scripts/client.mjs member-save <userId> <orgId>
node <this-skill>/scripts/client.mjs member-remove <userId> <orgId>
node <this-skill>/scripts/client.mjs member-lock <userId> <orgId> true|false
node <this-skill>/scripts/client.mjs post-save '<json>'
node <this-skill>/scripts/client.mjs role-save '{"roleName":"DEPT_LEADER","roleDesc":"Department leader approving requests"}'
node <this-skill>/scripts/client.mjs role-members <roleId> [<userId1,userId2>]
node <this-skill>/scripts/client.mjs role-posts <roleId> [<postId1,postId2>]
node <this-skill>/scripts/client.mjs post-management <policyId> [<opId1,opId2>]
node <this-skill>/scripts/client.mjs post-objects <policyId>
node <this-skill>/scripts/client.mjs post-data <postId>
node <this-skill>/scripts/client.mjs data-permission-save '<json>'
node <this-skill>/scripts/client.mjs data-permission-delete <dataPermissionId>
node <this-skill>/scripts/client.mjs grant-save '<json>'
```

Notes: `role-members`, `role-posts`, and `post-management` are replace APIs on the backend (the CLI unions them safely); `roleType=0` for business roles, `roleType=1` for admin roles; `roleDesc` is required.

---

## 4. Stage 2: Actions (Save → Sandbox Trial → Publish)

Keep application/request objects separate from effective historical records: write pending approvals to a request class and create effective historical records only on final appointment/approval. When an Action starts or advances a workflow, use the `query_runtime` `praxis_*` helpers documented in [Praxis helpers](references/praxis-helpers.md).

Closed-loop 3-step lifecycle (single entry point inside and outside the platform):

```bash
node <this-skill>/scripts/client.mjs actions
node <this-skill>/scripts/client.mjs action-save ./actions.json
node <this-skill>/scripts/client.mjs action-trial <actionId> '{"sample":{"objDatas":[{"className":"<class>","rows":[{"id":"sample-1"}]}],"relDatas":[],"vectorDatas":[]},"parameters":{"<param>":"<value>"}}'
node <this-skill>/scripts/client.mjs action-get <actionId>
node <this-skill>/scripts/client.mjs action-reexplain '{"ids":["<actionId>"],"missingOnly":true}'
node <this-skill>/scripts/client.mjs action-publish <actionId>
node <this-skill>/scripts/client.mjs action-retire <actionId>
```

- Never invent `id` (or `function.id`) on create: `action-save` creates a `PENDING_REVIEW` draft and returns the server-assigned `id`.
- `action-trial` (`POST /action/trial`) executes inside a disposable sandbox, validates preconditions, and records a canonical receipt keyed by `(domainId, codeHash, target, parameters)`. Any change to files, target, or parameter declarations invalidates the prior trial.
- `action-publish` (`POST /action/setStatus`) enforces two gates: (1) function explanation ready and matching current files; (2) latest trial for the current digest passed (`trialStatus=passed`). Never set `status=PUBLISHED` directly through `/action/save`.

---

## 5. Stage 3: Workflow Definition & Activation

Define all 7 decisions before saving: run class, `runContract`, step sequence, per-step `roleCode`, grant `scope` (`all` / `self_organization` / `self_subtree` / `self_descendants` / `initiated_by_self` / `assigned_to_self`), assignment/reassignment rules, and submission requirements.

`WorkflowStep` fields: `stepNo`, `name` (unique non-empty), `roleCode` (resolved at activation), `actionId`, `actionType` (`execute|approve`), `scope`, `description`, `actorPolicy` (`{mode: "none"|"rule"|"agent", ...}`), `invocationMode` (`manual`), `inputBindings`, `locked`, `caseScoped`.

- `actorPolicy` applies only to human steps. For `rule`, supply `metricViewId`/`metricRevision` and optional `parameterBindings` (`$run.*`, `$step.*`, `$business.*`) and `executionPrincipalId`. For `agent`, supply `agentId` and optional `instruction`; the AssignmentWorker runs the agent asynchronously and expects `{"assignedTo":"...","reason":"...","evidence":[...]}` from `candidates`.
- Whenever `assignedTo` (via `rule`/`agent` or pinning) must be enforced as the execution boundary, set `caseScoped: true` so activation does not write role-wide `role × action` grants; direct `/action/execute` calls without a Praxis Case execution token will be refused.
- Creating Actions must return `targetClass` and `run_id`/`id` so Praxis binds `actsOn` automatically.

```bash
node <this-skill>/scripts/client.mjs wf-save @workflow.json
node <this-skill>/scripts/client.mjs wf-query <workflowId>
node <this-skill>/scripts/client.mjs wf-activate <workflowId>
node <this-skill>/scripts/client.mjs wf-deactivate <workflowId>
node <this-skill>/scripts/client.mjs wf-delete <workflowId>
```

Check `activationNotes` after `wf-activate`: non-empty notes mean the auto-generated pending/detail MetricViews failed to generate. Deactivate before deleting an active workflow.

---

## 6. Stage 4: Task Triggers

```bash
node <this-skill>/scripts/client.mjs trigger-targets
node <this-skill>/scripts/client.mjs trigger-create '<json>'
node <this-skill>/scripts/client.mjs trigger-get <triggerId>
node <this-skill>/scripts/client.mjs trigger-status <triggerId> PUBLISHED <revision>
node <this-skill>/scripts/client.mjs trigger-run <triggerId>
node <this-skill>/scripts/client.mjs trigger-history <triggerId>
```

Only published, enabled, and non-paused triggers fire on schedule.

---

## 7. Stage 5: Verification

```bash
node <this-skill>/scripts/client.mjs verify <workflowId>
node <this-skill>/scripts/client.mjs domain-praxis-check <domainId>
node <this-skill>/scripts/client.mjs trigger-run <triggerId>
```

Write commands support `--dry-run` (prints request payloads locally without logging in or calling the server). This admin CLI intentionally omits `run`; execute Actions with `ontoplato-workflow-operator`.

---

## 8. Key Constraints & Safety

- One org tree per domain; `unit/save` generates `org-<uuid>` automatically.
- `position-save` requires `assigneeIds` array (`[]` clears assignments).
- Published Actions are frozen; create a new Action to change code.
- `approvalMode=twoKeys` compiles as a standard human step.
- `domain-create` requires an explicit `adminPassword` (encrypted with the instance's RSA public key).
- Confirm before deleting or deactivating live domain resources; never leave admin accounts permanently added to business roles for testing; never embed passwords, tokens, or API keys in skill files or replies.
