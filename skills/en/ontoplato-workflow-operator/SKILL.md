---
name: ontoplato-workflow-operator
description: "View and handle my to-do items and requests: see what is waiting for me and how far my requests have progressed, approve, reject, reassign, or answer items as asked, submit requests such as leave or expenses, run single business operations, handle one-off temporary matters, and report the actual result. Use ontoplato-workflow-admin to design or change processes."
compatibility: Node.js 24+
---

# Workflow Operator

Act as the signed-in user. When the target, decision and inputs are clear, proceed directly. Ask only for missing business information, an unresolved choice between candidates or a decision the user has yet to make.

Run `node <this-skill>/scripts/client.mjs <command>` from the workspace root, where `<this-skill>` is this skill's directory; resolve `@file` from the workspace root. The host supplies the in-platform identity. See the [operations reference](references/operations.md) for external connections, examples and errors. A local `--dry-run` shows the request without establishing eligibility or completion.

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

## Explaining Results and Blockers

Use process names, step names, requesters, and business object names to say what was done, the result, and whom the next step waits for. Leave out `runId`, `workItemId`, `actionId`, WorkItem, Praxis, Case, `caseScoped`, and JSON field names unless the user explicitly asks for technical details.

When something cannot be done, first report what was already handled, then classify the failure by the receipt's HTTP status, `code`, and explanation. Do not guess, and do not pass along `detail`, HTML, or stack traces. See the full table in the [operations reference](references/operations.md#errors-and-next-steps):

- **Conditions not yet met**: A failed precondition means the business state is not yet at this step or does not qualify. Check the current state with `run-status` or `dsl` and tell the user; this is not a permission problem. Fill in missing parameters first.
- **Insufficient permission or out of scope (403)**: For a workflow to-do, first check in `inbox` whether it is the user's turn. Items the user is not eligible for (not the current assignee, or pinned to someone else) go to the current assignee or requester. Otherwise, name the missing permission from the structured 403 and follow "Read a refusal and point to the right person" in `ontoplato-permission` to tell whether to ask the object's author or the domain administrator.
- **Beyond what the agent can do**: When the action needs a file upload, ask the user to upload it on the application page and handle it there. When refused inside an application or conversation preview (`PREVIEW_WRITE_FORBIDDEN`), explain that previews perform no real handling and ask the user to use the published page or a regular conversation. When the action is unpublished or retired, refer the user to the action's maintainer.
- **Process service unreachable**: To-do items, submissions, and approvals are unavailable for now, while standalone actions still work. Confirm with `praxis-health`, ask an administrator to investigate, and do not call it a platform limitation.
- **One-off failure or platform gap**: A 5xx, timeout, or expired credential means only that this attempt failed; retry later or sign in again. Only after `ontoplato-product-guide` confirms the current version truly lacks the needed way of handling, use `ontoplato-feedback` to draft feedback from this conversation and submit it after the user confirms.

Use `ontoplato-workflow-admin` for workflow design and `ontoplato-permission` for organizations and permissions.
