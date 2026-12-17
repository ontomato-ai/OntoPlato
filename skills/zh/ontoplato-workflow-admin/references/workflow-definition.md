# 流程定义和步骤动作

## 流程 Action 设计约束

一条 N 步流程通常需要 **N+1 个动作**：1 个发起动作 + 每步 1 个办理动作。动作的函数包格式、保存、沙箱试跑、发布与退休命令全部使用 `ontoplato-capability-builder`（`node <capability-builder>/scripts/capability.mjs action ...`）。此处仅列出流程编排特有的 Action 契约：

- 审批动作必须接受 `run_id`（业务对象 ID）、`decision`（`approved` / `rejected`）、`comment`，并回写业务状态、当前节点与审批人；通过 `submissionCriteria` 判定“当前是否轮到本步骤办理”。
- `approvalMode` 取 `auto | human | twoKeys`；`twoKeys` 当前无双人实现，仅编译为普通 `human` 步。
- **创建型 Action 绑定契约**：创建新业务对象的发起动作不应声明 `target`，必须 `print(json.dumps({...}, ensure_ascii=False))` 并返回 `targetClass` 与 `run_id`（或 `id`），供 Praxis 自动绑定新业务对象；仅返回 `{"completed": true}` 会导致后续 `$business.*` 派单和审批全部断链。
- **声明参数全部必填**：`function.parameters` 中声明的每个参数都是必填，Python 中的 `or 默认值` 不能将其变为可选。人工 WorkItem 办理无法临时补声明参数，页面流程须通过节点输入预先绑定，或省略声明由脚本内部生成。
- **申请单与任职/事实历史分离**：岗位、职称、职务晋升等审批不得在发起时预写历史事实表（如 `tech_gwdj` 仅保存真实生效的现任与历任记录），应单独建申请类（如 `tech_gwdj_apply`）作为 `runClassName`，在最终审批通过的 Action 中再关闭旧历史并新增真实现任记录；规则派单绑定申请类字段（如 `$business.target_hj_dj`）。
- **Action 内调用 Praxis**：必须使用运行时注入的 `query_runtime` 中 `praxis_*` 脚手架，严禁手写端口或拼接 URL，严禁把 `ONTOMATO_CALLER_TK` 声明为参数或输出到业务对象与日志中。承办主体参数须传 `praxis_step_candidates()` 返回的 `principal`（通常为 `loginCode`）。沙箱试跑携带真实调用人 token，调用 Praxis 可能产生外部副作用，重试前先按业务 ID 查重。完整函数契约见[Action 中的 Praxis 脚手架](praxis-helpers.md)。

## 固定流程

### `runContract`

```json
{
  "className": "leave_request",
  "idField": "id",
  "stepField": "current_node",
  "statusField": "status",
  "statusOpen": ["待办"],
  "statusDone": ["已完成"],
  "statusRejected": ["已驳回"],
  "assigneeField": "assignee_id",
  "orgField": "dept",
  "initiatorField": "applicant_id",
  "candidateField": "candidate_ids",
  "workflowRefField": "workflow_id"
}
```

- `idField` 缺省为 `id`；其余字段缺省表示对应投影能力不可用。
- `stepField` 与 `statusField` 必须是不同属性；`statusOpen` 至少一个值；开放 / 完成 / 驳回三组状态值不得重叠；激活时逐字段对照类定义校验。
- 声明 `runContract` 后，激活会自动生成“我的待办”“单据详情”两个已发布 MetricView（该自动生成要求目标域已配置可用 Embedding 向量模型；若未配置向量模型或生成失败，`wf-activate` 响应会在 `activationNotes` 中返回告警，该字段仅存在于 `wf-activate` 当次响应而不落库）。
- 多个流程共用同一运行类时，必须声明 `workflowRefField`，并由发起 Action 写入流程 ID。
- `scope` 使用 `self_organization` / `self_subtree` / `self_descendants` 须声明 `orgField`；`initiated_by_self` 须声明 `initiatorField`；`assigned_to_self` 须声明 `assigneeField`。

### 运行图、授权投影与 `caseScoped`

`definition` 是 Praxis 实际运行的 canonical v2 图；`steps` 是当前激活、角色授权和管理页所需的兼容投影。新编排优先写 `definition`，并保留语义一致的 `steps`。

`TaskNode` 的核心字段：

- `performer`：`human | service | agent`
- `actor`：`expansion / multiplicity / eligible / dispatch / selector / timing`
- `agent`：`performer=agent` 时必填的 Agent ID、指令、输出模式和超时
- `executionIdentity`：服务或 Agent 使用的真实执行身份
- `completionPolicy / joinPolicy / emptyPolicy`：多主体与并行汇合规则
- `authorization`：`roleCode / scope`
- `input / inputBindings / locked / caseScoped / wait / timeout`
- 图级 `startNode` 与 `transitions[]`，transition outcome 可为 `completed / approved / rejected / timed_out`，并可含声明式 `guard`

人工任务可用 `timeout: {"afterSeconds": 300}` 声明处理期限；到期后 WorkItem 记录系统结果 `timed_out`，节点沿声明的 `timed_out` 迁移继续，其他未处理项一并取消。超时不执行该人工节点的 Action，后续补偿由超时边后的节点处理。声明 `timeout` 的节点必须至少配置一条 `outcome="timed_out"` 的迁移；已提交的决定不被超时覆盖。

多人完成同一件事时先看[多主体完成策略](examples/multi-actor.md)：`expansion` 决定谁产生工作项，`completionPolicy` 决定全员/任一/法定人数，selector 不承担这个职责。Workflow 与 Agent 的组合见[Workflow 与 Agent 示例](examples/workflow-agent.md)。

以下是当前激活和管理页使用的 `steps` 授权投影示例：

```json
{
  "name": "请假申请",
  "description": "公司固定请假流程",
  "runClassName": "leave_request",
  "runContract": { "...": "..." },
  "steps": [
    {
      "stepNo": 1,
      "name": "提交申请",
      "roleCode": "DEPARTMENT_EMPLOYEE",
      "actionId": "act_leave_start",
      "actionType": "execute",
      "scope": "all",
      "description": "申请人提交"
    },
    {
      "stepNo": 2,
      "name": "部门领导审批",
      "roleCode": "DEPT_LEADER",
      "actionId": "act_leave_approve",
      "actionType": "approve",
      "scope": "self_subtree",
      "actorPolicy": { "mode": "none" },
      "invocationMode": "manual",
      "description": "审批本部门子树内的申请"
    }
  ]
}
```

当前 `WorkflowStep` 投影字段：`stepNo` / `name` / `roleCode` / `actionId` / `actionType` / `scope` / `description` / `actorPolicy` / `invocationMode` / `inputBindings` / `locked` / `caseScoped`。不要只用 `steps` 表达 v2 的多人展开、completionPolicy、transition guard 或 Agent performer；这些必须在 `definition` 中声明。

- **`name` 唯一**：步骤 `name` 非空且在流程内互不重复。
- **`roleCode` 解析**：空 `roleCode` 保存时即拒绝；域内是否存在该角色在**激活时**解析，缺失报 `The workflow names a role that does not exist in this domain: X`。
- **`actionType=approve`**：强制该步为 `human`，即便 Action 写 `auto`。
- **`scope`**：表示授权数据范围，不等于“当前负责人”。
- **兼容 `steps` 中的 `actorPolicy`**：它只投影 `human` 节点的最终承办人选择；canonical `definition` 中请写 `actor.eligible/dispatch/selector/timing`。`fixed` 服务节点不靠 `actorPolicy` 执行。
  - `mode: "none"`：角色池自行领取。
  - `mode: "rule"`：必须提供 `metricViewId` 与 `metricRevision`；`principalField` 默认 `principal`，返回值可经 `valueMap` 映射后校验是否属于步骤候选集。支持 `parameterBindings` 将冻结上下文映射到 MetricView 参数（`$run.id`、`$run.templateRef`、`$run.requester`、`$step.id`、`$step.ref`、`$step.roleCode`、`$business.className`、`$business.id`、`$business.<字段>`，覆盖同名静态 `parameters`；使用 `$business.*` 前 Run 必须已绑定业务对象）。
  - `mode: "agent"`：必须提供 `agentId`、**必填的 `executionPrincipalId`**（域内启用成员的用户 ID 或 `loginCode`）及可选 `instruction`；Praxis AssignmentWorker 按流程坐标向平台申请该成员的后台内部 API Key 后异步调用 Agent（传入 `runId`、canonical `nodeId` 或兼容 `stepId`、`candidates`），Agent 必须从 `candidates` 中选择并仅返回 `{"assignedTo":"...","reason":"...","evidence":[...]}`，由 AssignmentWorker 将 NodeInstance 从 `routing` 转为可办理，Agent 不直接办理 WorkItem。
  - `actorPolicy.executionPrincipalId`：`rule` 模式可选（留空默认使用当前触发/请求调用方凭据），`agent` 模式必填（激活时校验其为域内启用成员并预备该成员的后台内部 API Key）；它只决定派单阶段调用 MetricView/Agent 的身份，不是最终被选中的办理人，平台不再提供共享系统账号。
- **`caseScoped=true` 执行边界（核心安全口径）**：
  - 凡是需要以 WorkItem actor/assignedTo 作为执行权限边界的节点，**必须配置 `caseScoped: true`**。
  - 激活时**不会**写入角色级 `role × action` 全局授权，Action 只能携带 Praxis 为当前 Run、NodeInstance 和 WorkItem 承办主体签发的 Case 执行凭证调用，防止同角色其他成员绕过 WorkItem actor 直接执行 Action。
  - 若某 Action 仅出现在 ACTIVE 版本的 `caseScoped` 节点中，普通 `/action/execute` 不会回退到平台级 Action 权限，直接调用应返回未授权——**严禁通过补角色级授权来“绕过”该拦截**。
  - 候选人解析由 Praxis 使用服务身份调用数据引擎 `POST /internal/praxis/step-candidates`，直接按当前生效版本节点的 `role`/`principal`/`any` 资格与域内有效角色（含隐式 `domain_member`）实时解析，不再借用当前办理人的成员目录权限，也不依赖 `/workflow/grants`，因此 `caseScoped=true` 搭配 `rule|agent` 无需额外补普通角色授权。
- **`inputBindings` 与 `locked`**：`inputBindings` 从 Case `payload` 映射值写入 Action 参数；`locked` 列出的字段始终以 Case 为准，调用方不可覆盖。Run 仅在临时流程或至少含一个 `caseScoped` 步骤时自动创建 Case。
- **`invocationMode`**：当前唯一可执行模式为 `manual`；`automatic` 虽可保存编译，但人工步骤运行时会明确拒绝，固定步骤会忽略该字段。

## Case 型临时流程

无独立业务事实类的临时协作流程，由 Praxis 的 `workflow_case` 承载流转数据：

```json
{
  "name": "TMP-虚机申请",
  "temporary": true,
  "runClassName": "workflow_case",
  "caseFormSchema": {
    "type": "object",
    "required": ["cpu", "memory_mb", "disk_mb", "os"],
    "properties": {
      "cpu": {"type": "integer", "minimum": 1},
      "memory_mb": {"type": "integer", "minimum": 1024},
      "disk_mb": {"type": "integer", "minimum": 10240},
      "os": {"type": "string", "enum": ["centos", "ubuntu", "redhat"]},
      "host": {"type": "string", "minLength": 1},
      "ip": {"type": "string", "minLength": 1}
    }
  },
  "steps": [
    {"stepNo": 1, "name": "提交", "roleCode": "研发人员", "actionId": "act_expense_submit", "actionType": "execute", "caseScoped": true},
    {"stepNo": 2, "name": "办理", "roleCode": "研发人员", "actionId": "act_vm_create", "actionType": "execute", "caseScoped": true,
     "inputBindings": {"cpu": "payload.cpu", "memory_mb": "payload.memory_mb", "disk_mb": "payload.disk_mb", "os": "payload.os"},
     "locked": ["cpu", "memory_mb", "disk_mb", "os"]}
  ]
}
```

- `temporary: true` + `runClassName: "workflow_case"` 跳过业务事实类与 `runContract` 校验。
- `caseScoped: true` 不落角色级全局授权，`wf-grants` 中看不到这些步骤属于正常现象。
- `caseFormSchema` 仅支持 `type` / `required` / `enum` / `const` / `minimum` / `maximum` / `minLength` / `maxLength`。
- 验收时 `verify <workflowId>` 允许 `temporary=true` 替代 `runContract`；再由使用方按 `ontoplato-workflow-operator` 跑 `case-submit` / `case-fill` 验证校验与参数锁定。清理时先 `case-close`，再 `wf-deactivate` + `wf-delete`（已冻结 Run 与 Case 保留在 Praxis 账本）。
