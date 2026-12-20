# Praxis Helpers in Actions

Read this reference when an Action starts or advances an OntoPlato Workflow. Always use the platform-injected `praxis_*` helpers in `query_runtime`; never hardcode Praxis URLs, ports, or auth headers.

## Identity and Errors

- The runtime binds either an interactive login token or a background API key on the host and injects `ONTOMATO_PRAXIS_URL`, domain headers, and a per-execution `ONTOMATO_CALLER_TK` callback token into the sandbox; the host callback bridge supplies the matching upstream Praxis auth header.
- `requester`, `assignedBy`, `decider`, and Case actor come from the current caller. Never declare caller credentials as Action parameters or impersonate another subject.
- Helpers return Praxis JSON objects or arrays directly (no `{success, data}` wrapper).
- Non-2xx responses, `{error: ...}`, or `{success: false}` raise `RuntimeError`.

## Helper Contracts

| Helper | Arguments | Returns |
| --- | --- | --- |
| `praxis_list_runs(status=None, limit=None, target_class=None, target_id=None)` | Filter arguments; `target_class` and `target_id` must be passed together | `RunSummary[]` |
| `praxis_get_run(run_id)` | Run ID | `RunRecord` |
| `praxis_start_run(workflow_id, inputs=None, assignments=None, acts_on=None, goal_text=None, auto=True, variables=None, items=None, outcomes=None)` | Workflow ID and optional initial data, Run variables, expanded input rows, and upstream outcomes | `RunRecord` |
| `praxis_tick_run(run_id)` | Run ID | Updated `RunRecord` |
| `praxis_bind_run(run_id, target_class, target_id)` | Run ID and one business object | Updated `RunRecord` |
| `praxis_inbox(assignee=None)` | Optional principal matching the signed-in caller (defaults to caller) | `InboxItem[]` |
| `praxis_list_work_items(run_id, status=None)` | Run ID and optional WorkItem status | `WorkItem[]` |
| `praxis_get_work_item(run_id, work_item_id)` | Run ID and WorkItem ID | `WorkItem` |
| `praxis_assign_work_item(run_id, work_item_id, principal, assigned_by=None)` | Assign a canonical WorkItem | Updated `RunRecord` |
| `praxis_decide_work_item(run_id, work_item_id, verdict, comment=None)` | Canonical WorkItem `approve/reject` | Decided & ticked `RunRecord` |
| `praxis_answer_work_item(run_id, work_item_id, message, selected_option=None)` | Answer Agent `waiting_input` | Updated `RunRecord` |
| `praxis_subjects(role=None)` | Optional role code (requires domain member directory permission) | `CandidateReport` |
| `praxis_assign_step(step_id, principal=None, assigned_by=None)` | Legacy fixed-step compatibility; prefer WorkItems | Updated `RunRecord` |
| `praxis_decide_step(step_id, verdict, comment=None)` | Legacy fixed-step compatibility; prefer WorkItems | Decided & ticked `RunRecord` |
| `praxis_step_candidates(step_id)` | Runtime step ID | Minimal `CandidateReport` plus step fields |
| `praxis_case(run_id)` | Run ID | `CaseRecord` |
| `praxis_case_submit(run_id, payload)` | Run ID and payload object | Updated `CaseRecord` |
| `praxis_case_fill(run_id, payload)` | Run ID and payload object | Updated `CaseRecord` |
| `praxis_case_close(run_id)` | Run ID | Updated `CaseRecord` |

## Starting a Run

```python
run = praxis_start_run(
    workflow_id="campus_midterm_check_v1",
    inputs={
        "s1": {"task_id": params["task_id"]},
        "s2": {"task_id": params["task_id"]},
    },
    assignments={
        "s1": params["teacher"],
        "s2": params["director"],
    },
    acts_on=[
        {"targetClass": "school_task", "targetId": params["task_id"]},
    ],
    variables={"campaign": "2026-basic-info"},
)
```

Obtain `candidate.principal` (typically `loginCode`) from `praxis_step_candidates(step_id)` or `praxis_subjects(role=...)` rather than arbitrary member IDs.

`items[]` and `outcomes[]` feed `actor.expansion.kind="items"` and `"outcomes"` respectively. Each entry
requires `id` and may carry `owner` plus additional row data. Pass only the collection used by the graph.

## Key Record Shapes

- `RunSummary`: `id, templateRef, status, requester, createdAt, updatedAt` (no `nodes/workItems`; call `praxis_get_run` before acting).
- `RunRecord`: `id, status, requester, actsOn, model, nodes, workItems, transitions, steps`. Canonical `nodes[]` carry status/capability/performer/completionPolicy/output; `workItems[]` carry id/nodeInstanceId/nodeId/key/status/performer/actor/itemKey/outcomeKey/decision/output/interaction/error; `transitions[]` preserve the graph path.
- `steps[]` is only the fixed-step compatibility projection. Never confuse WorkItem ID, NodeInstance ID, Step ID, and business-object ID.
- `CandidateReport`: `roleCode, degraded, fallback, candidates[{principal, displayName}]` (`/subjects` also includes `roleIds`; `praxis_step_candidates` returns minimal `{principal, displayName}` plus `stepId`, `stepRef`, `assignee`, `assignedTo`; `degraded: true` means no subject directory is configured, not that the role has no members).
- `InboxItem`: canonical items carry `kind, runId, workItemId, nodeInstanceId, nodeId, workKey, actor, performer, itemKey, outcomeKey, input, interaction, waitingSince`; compatibility items may also carry `stepId, stepRef, decider, assignee, assignedTo, capabilityRef`.
- `CaseRecord`: `id, runId, workflowId, formSchema, payload, status, currentStep, requester, assignee, actsOnRefs, createdAt, updatedAt`.

## Idempotency

After a timeout on run creation, query existing runs by business object before retrying:

```python
existing = praxis_list_runs(
    target_class="school_task",
    target_id=params["task_id"],
    limit=2,
)
if existing:
    run = praxis_get_run(existing[0]["id"])
else:
    run = praxis_start_run(...)
```

If multiple runs match, narrow by workflow/status or report the ambiguity rather than guessing.
