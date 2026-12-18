---
name: ontoplato-workflow-admin
description: "Set up approval processes and automatic reminders: design, edit, or activate multi-step approval and handling processes such as leave, expense, or purchase requests; configure who approves, where a rejection returns, all-must-sign or any-one-approves steps, one-off temporary processes, and tasks triggered on a schedule or by data changes. Use ontoplato-workflow-operator to view or handle existing to-do items, and ontoplato-capability-builder when a single business operation is enough."
compatibility: Node.js 24+
---

# Workflow Admin

Start with the existing workflow and requested outcome. For a standalone Action, use `ontoplato-capability-builder`. Use a workflow to keep state across steps, hand work to another role or wait for an approval. Ask only about business choices that the definition and context cannot resolve, such as who approves or where a rejection returns.

## Choose the requested outcome

Run `node <this-skill>/scripts/client.mjs <command>` as the current caller. `<this-skill>` is this skill’s directory. Saving requires workflow save access and editing an existing definition also requires edit access to it. Use the permissions for each operation without assuming domain administration. See [Connection and ledger setup](references/environment.md) for onboarding and connection changes.

| Goal | Action and completion evidence |
| --- | --- |
| Inspect or plan | Read the definition with `wf-query [id]`. Look up roles with `subjects` if needed. Leave settings unchanged. |
| Create or edit a draft | Follow [Workflow definitions and step Actions](references/workflow-definition.md). Run `wf-save @workflow.json` and use the returned ID with `wf-query <id>` to check the change. A draft does not activate or grant step access. |
| Activate | Run `wf-activate <id>`, check the version and `activationNotes`, then use `verify <id>` for the active version. Repeating activation creates a new version and reissues grants. |
| Configure a trigger | Look up `trigger-targets`, follow the [trigger reference](references/triggers.md) and read the saved configuration. Do not run the trigger just to configure it. |
| Verify actual routing | Select relevant test identities and steps from [Verify an active workflow](references/verification.md). Distinguish verified behavior from configuration checks. |
| Deactivate or delete | Only on explicit request. `wf-deactivate <id>` revokes version grants and retains history. `wf-delete <id>` accepts only a draft or deactivated workflow. |

Delegate other layers and routine execution to their owning atomic skills—do not duplicate their rules or commands here:

| Task | Owning skill |
| --- | --- |
| Fact object types, attributes, relationships (including `n:n`), and data-source mappings | `ontoplato-model-builder` |
| Authoring, trialing, and publishing Actions, MetricViews, and Functions (`save -> trial -> publish`) | `ontoplato-capability-builder` |
| Org tree, members, positions, roles, three policy types, row/field data permissions, API Keys, and directory sync | `ontoplato-permission` |
| Maintaining and searching business knowledge | `ontoplato-knowledge-governance` |
| Routine initiation, inbox approvals, WorkItem handling, and business Action execution | `ontoplato-workflow-operator` |

In hosted sessions keep temporary payloads in `tmp/` relative to the workspace root.

## Explaining Results and Blockers

Tell the user what steps the process has, who handles each, which situation takes which branch, where a rejection returns, when it triggers automatically, whether it is a draft or active, and who will receive to-do items once active. Leave out Praxis, Workflow, WorkItem, Case, `runContract`, `roleCode`, `scope` values, performer, `caseScoped`, and internal IDs unless the user explicitly asks for technical details.

When something cannot be done, first report the completed steps (such as a saved draft), then classify the failure by the HTTP status, `code`, `message`, and `params` in the error, or by `activationNotes`. Do not guess, and do not pass along `detail`, HTML, or stack traces:

- **Missing data, action, or staffing**: When the run record lacks a field or organization field, hand off to `ontoplato-model-builder`; when a step's action is missing or unpublished, to `ontoplato-capability-builder`; when a step role has no members or handlers are outside the required organization, to `ontoplato-permission`. Say which step cannot take effect as a result.
- **Insufficient permission (403)**: Name the missing permission from the operation or object names in `params` (such as `operationLabel`, `objectKindLabel`, and `verbLabel`). For a missing management operation such as saving or activating workflows or maintaining triggers (`MANAGEMENT_FORBIDDEN`), ask the domain administrator to grant it. For missing edit rights on someone else's workflow (`OBJECT_FORBIDDEN` with `verb` `EDIT`) or another author's private draft (`PRIVATE_DRAFT`), ask its author or someone with edit rights to add the user as a collaborator.
- **Process service unreachable or not provisioned**: When a command reports the process service unreachable, or `domain-praxis-check` shows the domain is not yet provisioned, say how far the definition got, that activation or runs cannot proceed for now, and ask an administrator to check the service. This is not a platform limitation.
- **One-off failure or platform gap**: A 5xx, timeout, expired credential, or bad argument means only that this attempt failed; fix it and retry. Only after this skill's references and `ontoplato-product-guide` confirm the current version truly lacks the needed routing, use `ontoplato-feedback` to draft feedback from this conversation and submit it after the user confirms.

## Design the workflow

1. **Run object**: what business record represents one run (e.g., `leave_request`) → fact class + PK + fields.
2. **`runContract`**: field mapping for ID / current node / status / assignee on that class.
3. **Nodes and transitions**: which nodes exist, whether each performer is `service/human/agent`, and which outcomes/default branches are allowed.
4. **Step roles**: existing domain `roleName` values used as `roleCode`.
5. **Authorization scope (`scope`)**: `all`, `self_organization`, `self_subtree`, `self_descendants`, `initiated_by_self`, or `assigned_to_self`.
6. **Actor expansion and completion policy**: one person, all role members, any one, quorum, input rows, or upstream outcomes; decide separately whether `caseScoped` must lock execution to the current assignee.
7. **Submission requirements**: required initiation inputs versus server/script-computed fields.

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
- **Human task timeout**: A `performer:"human"` node may declare `timeout: {"afterSeconds": N}`. When it expires, Praxis records the system outcome `timed_out` on unhandled WorkItems, cancels remaining unfinished items at that node, and follows the node's explicit `outcome:"timed_out"` transition. Timeout does not execute the human node's Action; place any follow-up in nodes after the timeout transition.
- **Reassignment lock**: once a WorkItem is assigned, peers cannot snatch it; only the current assignee, Run `requester`, or an administrative role may reassign it.
- **Business preconditions stay on the Action**: Praxis manages ledger state and assignment; the Action's `submissionCriteria` still validates whether the business object is eligible.

## Roles, scope and activation

- Use `subjects` to check the domain role named by `roleCode` and its members. See `ontoplato-permission` for role and membership changes.
- **Step `scope` and org alignment**: `self_organization`, `self_subtree`, and `self_descendants` require `runContract.orgField` and valid org-tree membership.
- Activation freezes a version, grants step access and generates pending and detail queries. If `activationNotes` reports missing queries, distinguish those gaps from activation status and explain their impact.

## Command quick reference

| Command | Purpose |
| --- | --- |
| `login / me / me-full / ping` | Auth check and reachability |
| `domains / domain-create / domain-praxis-check [domainId]` | Domain management (`domain-create` requires explicit `adminPassword`) and Praxis check |
| `subjects` | Domain subjects and effective roles (check step role members) |
| `business-config / datasource-multi / praxis-multisource-save / praxis-multisource-check` | Business config and dual-source ledger routing |
| `wf-save / wf-query / wf-activate / wf-deactivate / wf-delete / wf-grants / wf-access` | Workflow authoring, activation, and grants |
| `trigger-list / trigger-get / trigger-targets / trigger-create / trigger-update / trigger-status / trigger-run / trigger-history / trigger-delete` | Task triggers and run history |
| `verify <workflowId>` | Static checks on an active version |

All write commands support `--dry-run`. This client intentionally omits `run`; execute business Actions via `ontoplato-workflow-operator`.

## Hard constraints and safety rules

- **Never put real passwords, tokens, or API Keys into skill files, logs, or transcripts**; use environment variables. `datasource-multi` and `praxis-multisource-save` mask common secret fields in `--dry-run`, but treat live responses and logs as sensitive.
- Organizations, roles, grants and workflows are **live domain data**. Only delete, deactivate or temporarily assign roles as explicitly requested. Revert temporary changes after verification.
- Published `Action` code is frozen; `Workflow` drafts carry no grants until activated; active workflows must be deactivated before deletion.
- Never bypass `caseScoped` or Case-only Action protection by adding direct role-level grants; execute only through `decide-item` on the current WorkItem as its assigned principal.
