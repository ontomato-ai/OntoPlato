# Workflow and Agent recipes

Agent can participate in three different roles:

| Situation | What Agent does | Node `performer` | Who completes the WorkItem |
| --- | --- | --- | --- |
| Agent selects a person | Chooses `assignedTo` from live candidates | `human` | The selected human |
| Agent performs work | Executes the node and returns output | `agent` | The Agent |
| Agent acts for a human | Executes as an actor and asks for missing input | `agent` | The Agent with `executionIdentity="actor"` |

Do not merge “Agent selects” and “Agent performs”. A selector only chooses an executor.

## Save shape

`definition` is the canonical `ontomato.workflow.v2` graph consumed by Praxis. `steps` remains the current grant and management projection. Advanced workflows should provide both, with matching Action and role semantics.

```json
{
  "name": "Agent draft then HR publish",
  "runClassName": "policy_draft",
  "runContract": {
    "className": "policy_draft",
    "idField": "id",
    "stepField": "current_node",
    "statusField": "status",
    "statusOpen": ["drafting", "review"],
    "statusDone": ["published"],
    "statusRejected": ["rejected"],
    "assigneeField": "reviewer_id",
    "initiatorField": "author_id",
    "workflowRefField": "workflow_id"
  },
  "steps": [
    {
      "stepNo": 1,
      "name": "Agent drafts policy",
      "roleCode": "POLICY_AUTHOR",
      "actionId": "act_agent_draft_policy",
      "actionType": "execute",
      "scope": "all"
    },
    {
      "stepNo": 2,
      "name": "HR reviews and publishes",
      "roleCode": "HR_SPECIALIST",
      "actionId": "act_publish_policy",
      "actionType": "approve",
      "scope": "all",
      "caseScoped": true
    }
  ],
  "definition": {
    "schema": "ontomato.workflow.v2",
    "ref": "workflow:policy-agent-draft",
    "version": 1,
    "startNode": "agent-draft",
    "nodes": [
      {
        "kind": "task",
        "id": "agent-draft",
        "name": "Agent drafts policy",
        "capability": "action:act_agent_draft_policy",
        "performer": "agent",
        "actor": {
          "expansion": { "kind": "none" },
          "multiplicity": "single",
          "eligible": { "kind": "requester" },
          "dispatch": "assign",
          "selector": { "kind": "none" },
          "timing": "onEnter"
        },
        "agent": {
          "id": "agent-policy-writer",
          "instruction": "Draft the policy and return JSON only.",
          "outputMode": "json",
          "timeoutMs": 120000
        },
        "invocationMode": "automatic",
        "executionIdentity": "requester",
        "startPolicy": "onEnter",
        "completionPolicy": "singleImmediate",
        "authorization": { "roleCode": "POLICY_AUTHOR", "scope": "all" },
        "input": { "format": "policy-v1" }
      },
      {
        "kind": "task",
        "id": "hr-publish",
        "name": "HR reviews and publishes",
        "capability": "action:act_publish_policy",
        "performer": "human",
        "actor": {
          "expansion": { "kind": "none" },
          "multiplicity": "single",
          "eligible": { "kind": "role", "roleCode": "HR_SPECIALIST" },
          "dispatch": "claim",
          "selector": { "kind": "none" },
          "timing": "onClaim"
        },
        "invocationMode": "manual",
        "executionIdentity": "actor",
        "startPolicy": "onEnter",
        "completionPolicy": "singleImmediate",
        "authorization": { "roleCode": "HR_SPECIALIST", "scope": "all" },
        "caseScoped": true,
        "input": {}
      }
    ],
    "transitions": [
      {
        "from": "agent-draft",
        "to": "hr-publish",
        "outcome": "completed",
        "priority": 0,
        "isDefault": true
      }
    ]
  }
}
```

## Agent selects a human

```json
{
  "kind": "task",
  "id": "choose-reviewer",
  "name": "Agent chooses reviewer",
  "capability": "action:act_reviewer_confirm",
  "performer": "human",
  "actor": {
    "expansion": { "kind": "none" },
    "multiplicity": "single",
    "eligible": { "kind": "role", "roleCode": "DEPT_LEADER" },
    "dispatch": "assign",
    "selector": {
      "kind": "agent",
      "agentId": "agent-review-router",
      "executionPrincipalId": "flow-admin",
      "instruction": "Select exactly one reviewer from candidates."
    },
    "timing": "onEnter"
  },
  "invocationMode": "manual",
  "executionIdentity": "actor",
  "startPolicy": "onEnter",
  "completionPolicy": "singleImmediate",
  "authorization": { "roleCode": "DEPT_LEADER", "scope": "self_subtree" },
  "input": {}
}
```

The Agent returns only `assignedTo`, `reason`, and `evidence`.

## Agent acts for a human and waits for input

```json
{
  "kind": "task",
  "id": "agent-proxy-check",
  "name": "Agent checks employee profile",
  "capability": "action:act_employee_check",
  "performer": "agent",
  "actor": {
    "expansion": { "kind": "none" },
    "multiplicity": "single",
    "eligible": { "kind": "principal", "id": "staff01" },
    "dispatch": "preset",
    "selector": { "kind": "none" },
    "timing": "onRunCreate"
  },
  "agent": {
    "id": "agent-employee-assistant",
    "instruction": "Ask the actor for a missing address, then return JSON.",
    "outputMode": "json"
  },
  "invocationMode": "automatic",
  "executionIdentity": "actor",
  "startPolicy": "onEnter",
  "completionPolicy": "singleImmediate",
  "authorization": { "roleCode": "STAFF", "scope": "assigned_to_self" },
  "input": {}
}
```

The WorkItem enters `waiting_input`; the actor answers with `answer-item`, and the same Agent session resumes.

## Debugging order

1. Inspect `template` for node performer, actor, selector, and Agent config.
2. Inspect `run-status` for `nodes`, `workItems`, and `transitions`.
3. `routing` means assignment selection is still in flight.
4. Inspect WorkItem `error`, `attempt`, and Agent Session/Run for execution failures.
5. `interaction.kind="agentQuestion"` means the correct actor must call `answer-item`.
