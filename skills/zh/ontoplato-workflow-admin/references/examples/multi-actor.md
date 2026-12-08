# 多主体工作项与完成策略

“是否需要多个主体都完成同一件事”由三个字段共同决定：

1. `actor.expansion`：工作项从哪里展开。
2. `actor.multiplicity`：每个展开单元生成几个工作项。
3. `completionPolicy`：生成多个工作项后，节点何时完成。

| 业务要求 | expansion | multiplicity | completionPolicy |
| --- | --- | --- | --- |
| 单个人办理一次 | `none` | `single` | `singleImmediate` |
| 角色内每个人都完成 | `actors` | `perUnit` | `all` |
| 任意一个人完成即可 | `actors` | `perUnit` | `any` |
| 至少 N 人完成 | `actors` | `perUnit` | `{"kind":"quorum","count":N}` |
| 至少 N% 完成 | `actors` | `perUnit` | `{"kind":"percentage","percent":N}` |
| 每条业务记录由记录负责人办理 | `items` | `perUnit` | 常用 `all` |
| 每个退回产出交回原产出人 | `outcomes` + `selection:"rejected"` | `perUnit` | 常用 `all` 或 `manual` |

## 全员都要完成

```json
{
  "kind": "task",
  "id": "all-staff-ack",
  "name": "每位员工确认本人信息",
  "capability": "action:act_confirm_profile",
  "performer": "human",
  "actor": {
    "expansion": { "kind": "actors" },
    "multiplicity": "perUnit",
    "eligible": { "kind": "role", "roleCode": "STAFF" },
    "dispatch": "assign",
    "selector": { "kind": "none" },
    "timing": "onEnter"
  },
  "invocationMode": "manual",
  "executionIdentity": "actor",
  "startPolicy": "onEnter",
  "completionPolicy": "all",
  "authorization": { "roleCode": "STAFF", "scope": "assigned_to_self" },
  "input": {}
}
```

这表示角色内每个成员都有一个独立 WorkItem；全部完成后节点才完成。

## 任意一人响应即可

```json
{
  "kind": "task",
  "id": "on-call-response",
  "name": "值班人员响应",
  "capability": "action:act_incident_response",
  "performer": "human",
  "actor": {
    "expansion": { "kind": "actors" },
    "multiplicity": "perUnit",
    "eligible": { "kind": "role", "roleCode": "ON_CALL" },
    "dispatch": "assign",
    "selector": { "kind": "none" },
    "timing": "onEnter"
  },
  "invocationMode": "manual",
  "executionIdentity": "actor",
  "startPolicy": "onEnter",
  "completionPolicy": "any",
  "authorization": { "roleCode": "ON_CALL", "scope": "assigned_to_self" },
  "input": {}
}
```

第一人完成后节点立即完成，其余未完成 WorkItem 会被取消。

## 达到法定人数

```json
{
  "actor": {
    "expansion": { "kind": "actors" },
    "multiplicity": "perUnit",
    "eligible": { "kind": "role", "roleCode": "ACADEMIC_COMMITTEE" },
    "dispatch": "assign",
    "selector": { "kind": "none" },
    "timing": "onEnter"
  },
  "completionPolicy": { "kind": "quorum", "count": 2 }
}
```

`count` 不能大于实际展开人数；人数不足时节点会保持未完成或按 `emptyPolicy` 处理。

## 按输入记录逐项办理

```json
{
  "actor": {
    "expansion": { "kind": "items", "source": "employees" },
    "multiplicity": "perUnit",
    "eligible": { "kind": "itemOwner" },
    "dispatch": "assign",
    "selector": { "kind": "none" },
    "timing": "onEnter"
  },
  "completionPolicy": "all"
}
```

`start` 时传入：

```json
{
  "items": [
    { "id": "row-1", "owner": "staff01" },
    { "id": "row-2", "owner": "staff02" }
  ]
}
```

每个 item 只允许其 owner 办理。

## 按上游产出逐项验收和退回

```json
{
  "kind": "task",
  "id": "hr-review",
  "capability": "action:act_employee_review",
  "performer": "human",
  "actor": {
    "expansion": {
      "kind": "outcomes",
      "sourceNode": "employee-check",
      "selection": "all"
    },
    "multiplicity": "perUnit",
    "eligible": { "kind": "role", "roleCode": "HR_SPECIALIST" },
    "dispatch": "assign",
    "selector": { "kind": "none" },
    "timing": "onEnter"
  },
  "completionPolicy": "all",
  "authorization": { "roleCode": "HR_SPECIALIST", "scope": "all" },
  "input": {}
}
```

退回节点：

```json
{
  "actor": {
    "expansion": {
      "kind": "outcomes",
      "sourceNode": "hr-review",
      "selection": "rejected"
    },
    "multiplicity": "perUnit",
    "eligible": { "kind": "outcomeOwner" },
    "dispatch": "assign",
    "selector": { "kind": "none" },
    "timing": "onEnter"
  },
  "completionPolicy": "all"
}
```

这样 HR 可以逐员工验收，只把被退回的那一条交回原员工，而不是让所有员工一起返工。

## 常见误区

- 用 `all` 表示“所有角色成员依次办理”：错。`all` 表示并行展开的全部 WorkItem 都完成；如果业务要求严格串行，应建多个节点。
- 用 `any` 后仍期待所有人收到结果：错。节点完成后剩余 WorkItem 会被取消。
- 用 `expansion: actors` 表示角色本身：错。其含义是按当前角色成员展开独立工作项。
- 用 selector 表示多主体：错。selector 只选一个人；多主体由 expansion 和 completionPolicy 决定。
- 配置了 `caseScoped` 却仍期待同角色其他成员看到该待办：错。只有 `assignedTo` 对应主体可见并可办理。
