---
name: ontoplato-workflow-operator
description: Inspect personal tasks and workflow progress, make requested decisions, assign or answer items, start workflows, execute standalone Actions and handle temporary Cases as the current user.
compatibility: Node.js 24+
---

# Workflow Operator

Act as the signed-in user. When the target, decision and inputs are clear, proceed directly. Ask only for missing business information, an unresolved choice between candidates or a decision the user has yet to make.

Run `node scripts/client.mjs <command>` from the skill directory. The host supplies the in-platform identity. See the [operations reference](references/operations.md) for external connections, examples and errors. A local `--dry-run` shows the request without establishing eligibility or completion.

## Choose the operation the user requested

| Request | Command and stopping point |
| --- | --- |
| List my tasks | Read `inbox` for work assigned to me. For `[]`, report “You have no pending tasks” and stop without checking requests I started. Otherwise list the workflows and current nodes. Use `item <runId> <workItemId>` only for missing details |
| Check requests I started | Use `runs --mine` to find requests by initiator. For a specific request, use `run-status <runId>` for its current node, assignee and reason for waiting or termination. Limit conclusions to records actually inspected. Partial results cannot establish the status of all requests |
| Approve, reject or reassign one item | Match the workflow, requester, business object and node in `inbox`. Follow the user's decision with `decide-item <runId> <workItemId> approve\|reject [comment]` or `assign-item <runId> <workItemId> <principal>` |
| Answer a workflow question | Read `interaction` for an `agentQuestion`. Use an existing answer or ask for the missing detail. Send it to the original session with `answer-item <runId> <workItemId> <message>` |
| Submit a new request | Find a matching ACTIVE workflow using `workflows "<request>"`. Build inputs from the start node in `template <workflowId>`, then call `start <workflowId> '<inputsJson>'` once. For initiation alone, report the returned progress and leave subsequent approvals pending |
| Execute a standalone Action | For an explicitly standalone Action or when no workflow matches, use `my-actions` or `find <keyword> [className]`. Use the returned parameters or `action <actionId>` to call `run <actionId> <json\|@file>` once |
| Handle a one-off Case | See [temporary workflows and cleanup](references/case.md). `temp-save` activates by default. Use `--draft` to save only and add `--run` only when asked to start a Run |

## Report the outcome shown by the service

- **Workflow or Action.** Use only the WorkItem for a step in a Run. Never also call `run` for that step. A `caseScoped` Action is tied to the current actor and can be absent from standalone candidates. The server enforces grants, scope and preconditions for standalone Actions.
- **Identifiers.** Use the current item's `runId` and `workItemId`. The approval Action's `run_id` parameter identifies the business object. Use `decide` or `assign` only for legacy fixed steps without WorkItems.
- **Requested step.** Report the item's result after one decision. Read `run-status` if overall progress matters. The engine advances automatic nodes. Distinguish waiting for an assignee, waiting for input and completion. Never act for the next assignee, change roles or edit the ledger directly.
- **Refusals.** Check the Action definition for missing parameters and ask only for unresolved business values. Explain the actual restriction without switching identity. Use `org-graph` only to identify a potential assignee.

Use `ontoplato-workflow-admin` for workflow design and `ontoplato-permission` for organizations and permissions.
