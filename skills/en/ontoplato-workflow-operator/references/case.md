# Temporary workflows and cleanup

Temporary workflows are implemented through the lifecycle `DRAFT → ACTIVE → run → deactivate → delete`. **Always prefer `temporary: true` + `runClassName: "workflow_case"` + `caseScoped: true`** so no role-level global grant is written and only the current Case assignee can execute:

```bash
# Save and activate a temporary workflow (--draft keeps DRAFT; --run starts immediately; --no-auto skips initial tick)
node <this-skill>/scripts/client.mjs temp-save tmp.json --run '{}'

# Read, fill, and close the Case
node <this-skill>/scripts/client.mjs case <runId>
node <this-skill>/scripts/client.mjs case-submit <runId> '{"cpu":2,"memory_mb":8192,"disk_mb":204800,"os":"centos"}'
node <this-skill>/scripts/client.mjs case-fill <runId> '{"host":"dev-02","ip":"192.0.2.12"}'
node <this-skill>/scripts/client.mjs tick <runId>
node <this-skill>/scripts/client.mjs case-close <runId>

# Deactivate and delete the temporary workflow (frozen Runs and Cases remain in the Praxis ledger)
node <this-skill>/scripts/client.mjs temp-clean <workflowId>
```

- **`caseScoped: true` semantics**: activation writes **no role-level `role × action` global grant**; only the current WorkItem actor may execute through Praxis. Same-role peers are denied on direct `run`, `decide-item`, and legacy `decide`.
- Only `requester` may call `case-submit`; only `requester` or current `assignee` may call `case-fill` and `case-close`; `locked` fields always read from Case `payload` and cannot be overridden; closed Cases are immutable.
- `temp-save` requires workflow `CREATE` and `workflow.lifecycle.change` permissions; ask an administrator if missing.
- After the one-off workflow is finished, clean up the workflow created for this task as agreed. Check `deactivated` and `deleted` in the `temp-clean` receipt. An ACTIVE response stops deletion. Frozen Run and Case records remain.
