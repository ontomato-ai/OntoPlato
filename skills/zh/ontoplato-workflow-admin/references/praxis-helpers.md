# Action 中的 Praxis 脚手架

仅当 Action 需要启动或推进 OntoPlato Workflow 时阅读本参考。使用平台注入的
`query_runtime` 中的 `praxis_*` 脚手架，不要自己写 Praxis 地址、端口或认证头。

## 身份与失败

- 运行时在宿主侧自动绑定交互登录令牌或后台 API Key，并向沙箱注入 `ONTOMATO_PRAXIS_URL`、域请求头和当次执行专用的 `ONTOMATO_CALLER_TK` 回调令牌；上游 Praxis 认证头由宿主回调桥自动补齐。
- `requester`、`assignedBy`、`decider` 和 Case actor 都来自当前调用主体。不要把调用凭据声明成 Action 参数，也不要冒充其他主体。
- helper 成功时直接返回 Praxis 的 JSON 对象或数组，没有 `{success, data}` 包装。
- 非 2xx、`{error: ...}` 或 `{success: false}` 会抛出 `RuntimeError`。

## 函数契约

| Helper | 入参 | 返回 |
| --- | --- | --- |
| `praxis_list_runs(status=None, limit=None, target_class=None, target_id=None)` | 查询条件；`target_class` 和 `target_id` 必须同时传 | `RunSummary[]` |
| `praxis_get_run(run_id)` | Run ID | `RunRecord` |
| `praxis_start_run(workflow_id, inputs=None, assignments=None, acts_on=None, goal_text=None, auto=True, variables=None, items=None, outcomes=None)` | Workflow ID 和可选创建数据、Run 变量、展开输入行与上游结果 | `RunRecord` |
| `praxis_tick_run(run_id)` | Run ID | 更新后的 `RunRecord` |
| `praxis_bind_run(run_id, target_class, target_id)` | Run ID 和一个业务对象 | 更新后的 `RunRecord` |
| `praxis_list_work_items(run_id, status=None)` | Run ID 和可选 WorkItem 状态 | `WorkItem[]` |
| `praxis_get_work_item(run_id, work_item_id)` | Run ID 和 WorkItem ID | `WorkItem` |
| `praxis_assign_work_item(run_id, work_item_id, principal, assigned_by=None)` | canonical WorkItem 指派 | 更新后的 `RunRecord` |
| `praxis_decide_work_item(run_id, work_item_id, verdict, comment=None)` | canonical WorkItem 的 `approve/reject` | 决定并 tick 后的 `RunRecord` |
| `praxis_answer_work_item(run_id, work_item_id, message, selected_option=None)` | 回答 Agent `waiting_input` | 更新后的 `RunRecord` |
| `praxis_assign_step(step_id, principal=None, assigned_by=None)` | 旧固定步骤兼容；优先 WorkItem helper | 更新后的 `RunRecord` |
| `praxis_decide_step(step_id, verdict, comment=None)` | 旧固定步骤兼容；优先 WorkItem helper | 决定并 tick 后的 `RunRecord` |
| `praxis_inbox(assignee=None)` | 可选主体（须与当前登录人一致，默认当前登录人） | `InboxItem[]` |
| `praxis_subjects(role=None)` | 可选角色编码（需域管理目录权限） | `CandidateReport` |
| `praxis_step_candidates(step_id)` | 运行时步骤 ID | 最小 `CandidateReport` 加步骤字段 |
| `praxis_case(run_id)` | Run ID | `CaseRecord` |
| `praxis_case_submit(run_id, payload)` | Run ID 和 payload 对象 | 更新后的 `CaseRecord` |
| `praxis_case_fill(run_id, payload)` | Run ID 和 payload 对象 | 更新后的 `CaseRecord` |
| `praxis_case_close(run_id)` | Run ID | 更新后的 `CaseRecord` |

## 发起 Run 的格式

```python
run = praxis_start_run(
    workflow_id="campus_midterm_check_v1",
    # canonical 节点 ID（或兼容模板步骤 ID）-> 该节点参数对象。
    inputs={
        "s1": {"task_id": params["task_id"]},
        "s2": {"task_id": params["task_id"]},
    },
    # canonical 节点 ID（或兼容模板步骤 ID）-> candidate.principal，通常就是 loginCode。
    assignments={
        "s1": params["teacher"],
        "s2": params["director"],
    },
    # 业务对象使用列表。
    acts_on=[
        {"targetClass": "school_task", "targetId": params["task_id"]},
    ],
    variables={"campaign": "2026-basic-info"},
)
```

不要把任意成员 ID 当成 `candidate.principal`。它应从
`praxis_step_candidates(step_id)` 或 `praxis_subjects(role=...)` 获取。

`items[]` 和 `outcomes[]` 分别供 `actor.expansion.kind="items"` 与 `"outcomes"` 展开使用；每项必须有 `id`，
可选 `owner` 及附加行数据。只传当前流程图实际使用的那一种集合。

## 返回结构

`RunSummary` 只用于列表：

```text
id, templateRef, status, requester, createdAt, updatedAt
```

摘要没有 `nodes/workItems`。需要判断或办理时必须先读取完整 Run。

`RunRecord` 常用字段：

```text
id, status, requester, actsOn, model, nodes, workItems, transitions, steps
```

canonical 执行主链：

```text
nodes[]: id, nodeId, round, status, capabilityRef, performer,
         completionPolicy, output, outcome, error
workItems[]: id, nodeInstanceId, nodeId, key, status, performer, actor,
             itemKey, outcomeKey, decision, output, interaction, error
transitions[]: id, fromInstanceId, fromNodeId, toNodeId, outcome, status
```

`steps[]` 仅保留为固定步骤兼容投影：

```text
id, stepRef, status, assignee, assignedTo,
decision, output, error
```

canonical WorkItem 使用 `runId + workItems[].id` 调用 WorkItem helper。`steps[].id` 只用于旧 Step helper；`steps[].stepRef` 才是 `s1`、`s2` 这类兼容模板步骤名。不要把 WorkItem ID、NodeInstance ID、Step ID 和业务对象 ID 混用。

`CandidateReport`：

```text
roleCode, degraded, fallback,
candidates[{principal, displayName}]   # /subjects 额外包含 roleIds
```

步骤候选（`praxis_step_candidates`）还会带 `stepId`、`stepRef`、`assignee`、`assignedTo`，
仅返回最小候选字段 `principal` 与 `displayName`。
`degraded: true` 表示该部署没有主体目录，不等于这个角色没有成员。

`InboxItem` 可能是 canonical WorkItem、Agent 问题或旧固定步骤：

```text
kind, runId, workItemId, nodeInstanceId, nodeId, workKey, actor, performer,
itemKey, outcomeKey, input, interaction, waitingSince

# 兼容项仍有：
stepId, stepRef, decider, assignee, assignedTo, capabilityRef
```

`CaseRecord`：

```text
id, runId, workflowId, formSchema, payload, status, currentStep,
requester, assignee, actsOnRefs, createdAt, updatedAt
```

## 幂等

创建超时后，先按业务对象查询已有 Run，再决定是否重试：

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

如果返回多条 Run，不要猜应该复用哪一条。应按业务规则补充 Workflow/状态条件，
或明确报告歧义。
