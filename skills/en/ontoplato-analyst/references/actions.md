# Action Command Reference

To-do items and approvals use `ontoplato-workflow-operator` (Praxis `inbox` is the sole source of to-do truth, handled via `decide-item`).

This skill's bundled CLI (`node <this-skill>/scripts/ontomato.mjs`) retains only two thin wrappers for standalone action discovery and execution, strictly bounded by the authenticated subject and active role grants:

| Command | Purpose |
| --- | --- |
| `actions` | Calls `POST /action/queryList` (`purpose: "execute"`) to list candidate actions granted to the caller's effective roles, including `agentAvailable` flags |
| `run <actionId> [<json\|@file>]` | Calls `POST /action/execute` to run one authorized action; write actions return `{"completed":true}` and actual changes must be read back via `ontoplato-query` |

## Refusal Layers and Boundaries

The executor checks three layers in order and exits with code 1 on refusal. Never work around refusals or treat them as empty results:

1. **Action execution grant** (`No role grants this action`): Your roles hold no active direct grant or active-workflow grant (draft or inactive workflows confer no grants).
2. **Declared target object** (`outside the scope granted`): The declared target is unreadable or outside your role's row permissions and granted scope.
3. **Business preconditions** (`Action preconditions are not met`): Stored business state does not satisfy the action's precondition. Do not retry with different parameters, do not pass an identity parameter, and do not use `run` to probe whether a step exists.

If the step belongs to an active Praxis workflow run, use `inbox` → `decide-item` through `ontoplato-workflow-operator` instead of calling `run` directly on the same step.
