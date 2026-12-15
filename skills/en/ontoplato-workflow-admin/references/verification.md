# Verify an active workflow

Use this for an active version only. Inspect drafts with `wf-query <workflowId>` without activating them.

## Active version checks

```bash
node <this-skill>/scripts/client.mjs verify <workflowId>
```

Checks include: `status=ACTIVE`, `version>=1`, a canonical `definition` with schema `ontomato.workflow.v2`, unique node IDs, a valid `startNode` and transition endpoints, valid `capability/performer/completionPolicy` on every node, `actor` on human nodes, `agent.id/instruction` on Agent nodes, valid `actor` expansion/multiplicity/dispatch/selector combinations (including `assign` for `actors` expansion), a `human` performer with positive `afterSeconds` no greater than one year and at least one `outcome="timed_out"` transition for every node declaring `timeout`, and a non-empty `steps` grant projection. When `runContract` is declared, both published generated MetricViews (`pending` and `detail`) for the active version must actually exist. The projection layer also verifies every step's `roleCode` has members, non-empty `actionId`, compatibility `invocationMode=manual`, and complete `actorPolicy` (`metricViewId/metricRevision` for `rule`, `agentId` and mandatory `executionPrincipalId` for `agent`). Fix every failure before dynamic testing.

## Exercise workflow behavior

For a requested end-to-end exercise, use authorized test identities, an appropriate environment and test data. Select only the relevant cases below. Use `ontoplato-workflow-operator` and do not assign yourself roles for verification.

1. Initiation Action returns `targetClass` and `run_id` / `id`;
2. Use `run-status` to inspect `nodes[]`, `workItems[]`, and `transitions[]`; human work should use `POST /runs/:runId/work-items/:workItemId/decide`, Agent questions use `answer-item`, and paused fixed work resumes with the correct execution principal's `tick`;
3. **Applicable negative cases**: repeat decision on the wrong WorkItem, unauthorized user (`notGranted`), non-assignee peer calling a `caseScoped` Action directly (unauthorized), and rejection (correct outcome and no continuation down the wrong branch);
4. For multi-actor nodes, exercise the actual `all`, `any`, or `quorum` policy and verify whether remaining WorkItems are cancelled or retained;
5. When a node declares `timeout`, let a WorkItem expire without a decision in the test environment and verify that the old WorkItem becomes `timed_out`, the node follows its explicit `timed_out` transition, and a decision submitted before expiry is not overwritten;
6. Verify Triggers with `trigger-run` and `trigger-history`; for HTTP/MQ also verify Trigger Run source, Workflow Run ID, and `variables.event`.
