# Action Command Reference

Use `ontoplato-workflow-operator` for items in a workflow. Read `inbox` to list pending items. Approval requires the user's decision.

`node <this-skill>/scripts/ontomato.mjs <command>`

| Command | Purpose |
| --- | --- |
| `actions` | List standalone candidates available to the current identity. Check `agentAvailable` and `agentUnavailableReason` |
| `run <actionId> [<json\|@file>]` | Execute a requested standalone Action once. Success returns `{ok,actionId,result,spendTimeMs}`. Report the change shown in the result. If it only confirms execution, inspect the target with `ontoplato-query` as needed |

Report the actual refusal, such as a missing grant, an unreadable or out-of-scope target, or an unmet business precondition. Do not treat a rejection as an empty result, change identities or probe with repeated runs.
