# Workflow 与 Agent 配合场景

先区分 Agent 在流程中的三个不同角色：

| 场景 | Agent 做什么 | Workflow 中的 `performer` | 最终工作项由谁完成 |
| --- | --- | --- | --- |
| Agent 选人 | 从候选主体中提出 `assignedTo` | `human` | 被选中的真人 |
| Agent 执行工作项 | 真正完成节点并产出结果 | `agent` | Agent |
| Agent 代办 | 以员工主体执行，缺信息时等待员工回答 | `agent` | Agent，`executionIdentity="actor"` |

不要把“Agent 选人”和“Agent 执行”混成一个节点。选择器只解决“谁办理”，不会替被选中的人完成工作项。

## 保存结构

当前平台保存 Workflow 时支持：

- `definition`：Praxis 实际执行的 `ontomato.workflow.v2` 节点和迁移图。
- `steps`：当前平台生成角色授权、校验角色成员和保持管理页兼容所需的步骤投影。

高级场景应同时提供两者。`steps[].actionId`、`roleCode` 与 `definition.nodes[].capability`、`authorization.roleCode` 必须表达同一件事。

```json
{
  "name": "Agent 起草后人工发布",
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
      "name": "Agent 起草政策",
      "roleCode": "POLICY_AUTHOR",
      "actionId": "act_agent_draft_policy",
      "actionType": "execute",
      "scope": "all"
    },
    {
      "stepNo": 2,
      "name": "HR 审核并发布",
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
        "name": "Agent 起草政策",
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
          "instruction": "根据输入起草政策，只返回 JSON。",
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
        "name": "HR 审核并发布",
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

## Agent 只负责选人

此时节点仍是 `performer: "human"`。Agent 只返回 `assignedTo`，实际工作项进入被选人的 `inbox`。

```json
{
  "kind": "task",
  "id": "choose-reviewer",
  "name": "Agent 选择负责人",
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
      "instruction": "只从 candidates 中选择一位最合适的负责人。"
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

Agent 必须只返回：

```json
{
  "assignedTo": "leader01",
  "reason": "候选人中只有 leader01 负责该组织子树",
  "evidence": ["live-candidates"]
}
```

## Agent 代办并等待员工补充

`executionIdentity: "actor"` 表示 Agent 代表工作项 `actor` 执行。Agent 需要信息时，工作项进入 `waiting_input`；员工通过 `answer-item` 回答后，同一 Agent Session 恢复。

```json
{
  "kind": "task",
  "id": "agent-proxy-check",
  "name": "Agent 代办员工核对",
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
    "instruction": "缺少地址时向 actor 发起问题，得到回答后只返回 JSON。",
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

## Agent 输出驱动路由

Agent 的 `outputMode="json"`，后续 transition 使用 `guard.path` 读取 `{ outcome, output }`。终止工作项的输出集合通常位于 `/output/0/...` 或 `/output/...`，以实际节点 `completionPolicy` 为准。先用 `run-status` 检查持久化 WorkItem 输出，再配置 guard。

```json
{
  "from": "agent-risk",
  "to": "manual-review",
  "outcome": "approved",
  "priority": 10,
  "isDefault": false,
  "guard": {
    "path": "/output/0/risk",
    "operator": "eq",
    "value": "high"
  }
}
```

## 排查顺序

1. `template <workflowId>`：确认节点 `performer`、`actor` 和 selector。
2. `run-status <runId>`：看 `nodes[]`、`workItems[]`、`transitions[]`。
3. Agent 选人未完成：看节点是否停在 `routing`，并检查 selector 的 `executionPrincipalId` 和候选集。
4. Agent 执行失败：检查 WorkItem 的 `error`、`attempt` 和 Agent Session/Run。
5. Agent 等待输入：检查 `interaction.kind="agentQuestion"`，由正确 actor 调用 `answer-item`。
