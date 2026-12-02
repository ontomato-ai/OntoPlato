# Praxis Helpers in Actions

Read this reference when an Action starts or advances an OntoPlato Workflow. Always use the platform-injected `praxis_*` helpers in `query_runtime`; never hardcode Praxis URLs, ports, or auth headers.

## Identity and Errors

- The runtime injects `ONTOMATO_PRAXIS_URL`, the caller's `ONTOMATO_CALLER_TK`, and domain headers.
- `requester`, `assignedBy`, `decider`, and Case actor come from the signed-in caller. Never declare the caller token as an Action parameter or impersonate another subject.
- Helpers return Praxis JSON objects or arrays directly (no `{success, data}` wrapper).
- Non-2xx responses, `{error: ...}`, or `{success: false}` raise `RuntimeError`.

## Helper Contracts

| Helper | Arguments | Returns |
| --- | --- | --- |
| `praxis_list_runs(status=None, limit=None, target_class=None, target_id=None)` | Filter arguments; `target_class` and `target_id` must be passed together | `RunSummary[]` |
| `praxis_get_run(run_id)` | Run ID | `RunRecord` |
| `praxis_start_run(workflow_id, inputs=None, assignments=None, acts_on=None, goal_text=None, auto=True)` | Workflow ID and optional initial data | `RunRecord` |
| `praxis_tick_run(run_id)` | Run ID | Updated `RunRecord` |
| `praxis_bind_run(run_id, target_class, target_id)` | Run ID and one business object | Updated `RunRecord` |
| `praxis_assign_step(step_id, principal=None, assigned_by=None)` | Runtime step ID; `principal=None` clears assignment | Updated `RunRecord` |
| `praxis_decide_step(step_id, verdict, comment=None)` | Runtime step ID; `verdict` is `approve` or `reject` | Decided & ticked `RunRecord` |
| `praxis_inbox(assignee=None)` | Optional principal matching the signed-in caller (defaults to caller) | `InboxItem[]` |
| `praxis_subjects(role=None)` | Optional role code (requires domain member directory permission) | `CandidateReport` |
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
)
```

Obtain `candidate.principal` (typically `loginCode`) from `praxis_step_candidates(step_id)` or `praxis_subjects(role=...)` rather than arbitrary member IDs.

## Key Record Shapes

- `RunSummary`: `id, templateRef, status, requester, createdAt, updatedAt` (no `steps`; call `praxis_get_run` before acting on steps).
- `RunRecord`: `id, status, requester, actsOn, steps` where each step has `id` (runtime step ID for assign/decide), `stepRef` (template step key such as `s1`), `status`, `assignee`, `assignedTo`, `decision`, `output`, `error`. Never confuse `steps[].id` with `steps[].stepRef`.
- `CandidateReport`: `roleCode, degraded, fallback, candidates[{principal, displayName}]` (`/subjects` also includes `roleIds`; `praxis_step_candidates` returns minimal `{principal, displayName}` plus `stepId`, `stepRef`, `assignee`, `assignedTo`; `degraded: true` means no subject directory is configured, not that the role has no members).
- `InboxItem`: `runId, stepId, stepRef, decider, assignee, assignedTo, capabilityRef, input, waitingSince`.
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
