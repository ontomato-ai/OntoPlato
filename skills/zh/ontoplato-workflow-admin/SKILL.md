---
name: ontoplato-workflow-admin
description: "以域管理员身份维护 OntoPlato 概念组件并固化业务流程：事实对象、Action、Workflow v2 节点/迁移、Agent performer 与 selector、多主体 WorkItem 完成策略、Case、Praxis multiSource 账本、HTTP/MQ Trigger 与静态/动态验收。"
compatibility: Node.js 24+
---

# 流程编排

本技能负责 OntoPlato 域内的**概念组件维护与流程编排交付**：维护事实层、能力层与流程相关授权衔接，将业务流程定义为可发布、可授权的固定流程或 Case 型临时流程，配置 Praxis 账本双源与任务触发，并完成静态与动态验收。

- **日常发起、待办审批与办理**：使用 `ontoplato-workflow-operator`，本技能不执行日常业务 Action。
- **权限体系完整配置**（组织树、成员、岗位、角色、三类策略、行/字段数据权限、API Key、外部身份同步）：详见 `ontoplato-permission`，本技能仅说明流程步骤授权衔接要点。
- **Action 与 MetricView 函数包开发规范及 Action 三步发布闭环**（`# ontomato-python:2`、`save -> trial -> publish`）：唯一权威规范见 `ontoplato-capability-builder`。
- **典型配置先读附件**：[Workflow 与 Agent](references/examples/workflow-agent.md)、[Trigger 与 HTTP/MQ](references/examples/trigger-ingress.md)、[多主体完成策略](references/examples/multi-actor.md)。主提示只保留选型规则和入口。

OntoPlato 负责定义、发布和授权能力；Ontopraxis（Praxis）把生效的 Workflow 编译成冻结的 RunTemplate，维护 `Run → NodeInstance → WorkItem → NodeTransition` 状态并驱动工作项流转。两边需同时成立：

| 要素 | 作用 | 不是 |
| --- | --- | --- |
| `Workflow` + `definition` | **运行图与发布单元**：Praxis 用生效版本编译 RunTemplate；节点、迁移、参与者展开和完成策略都在这里 | 不是业务事实类，也不是 Action 本身 |
| `steps` 授权投影 | 当前平台激活时生成 `role × action` 授权、校验角色成员并保持管理页兼容 | 不是第二套运行图 |
| 节点 `capability` / `Action` | 真正干活的写函数；谁能跑、何时能跑的业务条件写在 Action 自己身上 | 不是流程节点 |
| `authorization.roleCode` / 兼容 `roleCode` | 授权主体：激活时按 `roleName` 解析为域内角色 | 不是最终承办人 |
| `runContract` | 业务运行对象上的字段投影：单号 / 当前节点 / 状态 / 负责人 | 不是表结构 |

核心运行时规则：

- **节点 performer 决定谁执行**：`service` 由服务身份自动执行，`human` 必须由真人 WorkItem 完成，`agent` 由 Agent 完成 WorkItem。
- **参与者展开决定有多少工作项**：`actor.expansion` + `multiplicity` 生成一个人、多个人、多条记录或多条上游产出的 WorkItem；`completionPolicy` 再决定 `singleImmediate / all / any / quorum / percentage / manual` 何时完成。
- **规则或 Agent selector 只选人**：`performer:"human"` 的节点即使 selector 是 `agent`，Agent 也只返回 `assignedTo`，实际办理仍是真人。Agent 真正执行时节点必须是 `performer:"agent"` 并配置 `agent.id/instruction`。
- **按节点类型选择执行身份。** 人工节点使用 `actor`，服务和 Agent 节点使用 `requester / triggerExecutor / system / {kind:"principal",id}`。以审批人身份回写时，把写入动作配置在审批节点。
- **人工 WorkItem 办理**：Praxis 创建 NodeInstance 和 WorkItem 后等待办理。`available/assigned` 工作项由 eligible 主体领取或指派。`waiting_input` 表示 Agent 正在等待执行主体补充信息。
- **承办人改钉**：Praxis 提供 WorkItem assignment 接口；已钉住的工作项仅当前承办人、Run `requester` 或管理角色可改钉，同角色成员不可抢单。
- **业务前置条件仍在 Action**：Praxis 管理运行账本和承办人，Action 的 `submissionCriteria` 继续判定业务对象是否处于可办理状态。
- **域开通自动完成**：新域创建后，OntoPlato 后台自动调用 Praxis 内部开通接口写入全局注册表、创建 `ledger_<domainId>` schema 并热加载；不要新增域环境变量，也不要重启 Praxis。

当前工作流管理页对**已有流程仅提供“查看”**，修改流程定义必须通过本技能的 `wf-save` 接口，不要把页面“编辑”当成写入路径。

---

## 连接方式与前置条件

- 运行环境需具备 Node.js 24+（脚本只使用 Node 内置模块），且目标 OntoPlato 服务已部署、持有**域管理员**账号。
- **对象创建前置授权**：新建 Action 与 Workflow 要求当前账号角色持有 `ACTION` 与 `WORKFLOW` 的 `CREATE` 对象授权（如遇 `403 CREATE_FORBIDDEN`，请先按 `ontoplato-permission` 在治理页 `/permissions/policies` 的 `postType=3` 策略页面操作中为角色补齐 `CREATE` 授权，平台内可配合 `ontoplato-page-operator` 填表交用户确认）。
- **业务库类型与类名格式前提**：对象类名须符合当前域所配业务库适配器的命名规范（例如域的业务库配置为 `m3` 时，类名须符合其 `/...` 路径格式；使用常规 SQL 风格类名须先确认域业务库已配置为关系型数据源）。
- **多数据源生效边界**：通过 `praxis-multisource-save` / `datasource-multi` 保存 `multiSource` 后，下一条查询会读取最新配置，不需要重启数据引擎。内置 Praxis 账本使用 `ledger.builtin=true`，由数据引擎服务端在保存时通过内部通道解析并加密保存 `ontopraxis_reader_<domainId>` 连接（读出时打码）；自定义账本仍由调用方提供连接。
- 下文 `<this-skill>` 表示本技能 `SKILL.md` 所在目录；JSON 参数支持内联 JSON（`{...}`）、文件路径（`file.json`）或 `@file.json`；所有写命令均支持 `--dry-run`（纯本地打印请求，不登录、不访问服务端、不落库）。
- 端点配置（以平台前端基础地址 `ONTOMATO_URL` / `<envUrl>` 如 `http://host:3000` 为准，缺省时回退读取当前目录或技能目录 `application.yml`）：
  - `ONTOMATO_ONTOLOGY_URL`（或 `OA_BASE`）：数据引擎入口，默认 `<envUrl>/api/data-query`；
  - `ONTOMATO_PRAXIS_URL`（或 `PRAXIS_BASE`）：Praxis 入口，默认 `<envUrl>/api/praxis`；
  - `ONTOMATO_WORKBENCH_URL`（可选覆盖）：工作台根地址 `<envUrl>`（脚本自动补齐 `/api`）；
  - 仅在用户名 + 密码模式下可配置 `OA_AUTH`（默认 `<envUrl>/api/data-query/sso` 或部署指定的认证入口）。
- 认证方式（无默认账号；优先级：平台托管回调 `ONTOMATO_EXECUTION_CALLBACK` > 命令行参数 `--token` / `--api-key` / `--user`+`--password` > 环境变量 `ONTOMATO_API_KEY` > `ONTOMATO_TK` > `OA_CODE`+`OA_PASS`+`OA_DOMAIN` > `application.yml`）：
  1. **OntoPlato API Key**：`ONTOMATO_API_KEY`（兼容 `OA_API_KEY`）或 `--api-key <key>`；
  2. **平台 token**：`ONTOMATO_TK`（兼容 `OA_TOKEN`）或命令行 `--token <tk>`；
  3. **用户名 + 密码**：`OA_CODE` + `OA_PASS` + `OA_DOMAIN` 或 `--user` / `--password` / `--domain`。
- 在平台 Agent 运行时内，宿主会自动注入回调地址与凭据；平台外运行时配置环境变量或 `application.yml` 即可，命令用法完全一致。

```bash
node <this-skill>/scripts/client.mjs ping
node <this-skill>/scripts/client.mjs me
node <this-skill>/scripts/client.mjs subjects
```

`ping` 连不上时先排查服务环境，不要继续修改流程定义。

---

## 1. 概念组件维护范围

本技能维护**应用层以外的本体概念组件**（事实层、能力层与治理层衔接）；应用、面板、投影及产品层智能体定义由 `ontoplato-app-builder` / `ontoplato-agent-builder` 负责。

| 层级 | 维护入口 |
| --- | --- |
| 事实层 | `/ontology/objects`、`/ontology/attributes`、`/ontology/relations`、`/ontology/knowledge`、`/ontology/visual-modeling` |
| 能力层 | `/ontology/assets/metrics`、`/ontology/assets/functions`、`/ontology/assets/actions`、`/ontology/assets/workflows`、`/ontology/assets/triggers`、`/ontology/skills` |
| 跨层只读核对 | `/ontology/assets/capability-map` |
| 治理层 | `/permissions/members`、`/permissions/roles`、`/permissions/policies`、`/permissions/organization` |

对象类型、属性、关系和能力命令的保存后回读顺序见[概念组件维护](references/concept-components.md)。其中 `relationship-create/update` 只维护直接连接列，不能声明 `n:n`；多对多关系须用 `ontoplato-model-builder` 的 `get-ontomap` / `set-ontomap` 修改并回读，完整保留 `type` 与三个 `linkTable*` 字段。业务知识写入请走 `ontoplato-knowledge-governance`，不要绕过治理流程。

---

## 2. 业务库 + Praxis 账本 `multiSource`

OntoPlato 的 `multi` 适配器将业务对象路由到业务库，将 Run / Case / NodeInstance / NodeTransition / WorkItem / Artifact / Agent 执行与人工决定路由到 Praxis 账本库 `ledger_<domainId>`。保存前先确认域已自动开通：

```bash
node <this-skill>/scripts/client.mjs domain-praxis-check <domainId>
node <this-skill>/scripts/client.mjs praxis-multisource-save @praxis-multisource.json
node <this-skill>/scripts/client.mjs praxis-multisource-check
```

完整载荷、13 个只读视图、连接约束与跨源验收见[业务库与 Praxis 账本 multiSource](references/praxis-multisource.md)。核心要点：

- `business` 源可写（`readOnly=false`）；`ledger` 源必须只读（`readOnly=true`）且使用数据库只读 `reader` 角色。
- 内置 Praxis 账本只声明 `{"builtin":true}`；真实 `jdbcUrl`、reader 角色和密码由数据引擎服务端在保存时解析并加密落盘（读出时打码），不得写入 skill 配置。
- 最新 Praxis 账本包含 **13 个只读视图**：`workflow_run`、`workflow_case`、`step_run`、`node_instance`、`node_transition`、`work_item`、`artifact`、`approval_decision`、`model_decision`、`context_assembly`、`assignment_request`、`agent_execution_request`、`agent_mailbox_item`（Workflow v2 主链是 `node_instance/node_transition/work_item/artifact`，Agent 执行看 `agent_execution_request/agent_mailbox_item`，不要沿用旧的 5/7 视图清单）。
- 每个本体类只能路由到一个源，不可重名或嵌套 `multi`；跨源不能 JOIN，需先按 `workflow_run.acts_on_class` / `acts_on_id` 查 Run，再查业务对象。
- 保存 `multiSource` 后无需重启；后续查询、Action 和 DSL 会使用新配置。

---

## 3. 与权限体系的衔接（详述见 `ontoplato-permission`）

流程步骤通过角色和组织范围衔接平台权限体系，开始编排前需确认以下事实（完整组织树、成员、岗位、角色、行/字段数据权限、API Key 与外部身份同步配置均见 `ontoplato-permission`）：

- **三类权限策略（`PolicyTypes`）**：
  - `postType=1`：**接口权限策略**，按属主声明的功能组授予查看（`READ`）或更改（`CHANGE`）；
  - `postType=2`：**业务数据策略**，配置域内对象类的行/字段数据权限（`fullData=1` 表示全部业务数据权限）；
  - `postType=3`：**入口与对象策略**，授予具体入口及入口带出的面板、投影、组件、智能体、动作和指标。
- **角色与步骤绑定**：流程步骤的 `roleCode` 必须在域内已有角色（`roleName`）中存在，且该角色至少有有效成员（通过 `role-members` 直接加入，或通过组织授权 `grant-save` 在 `organization` / `subtree` / `position` 上授予角色）。普通业务角色使用 `roleType=0`，不要随意创建管理角色（`roleType=1`）。
- **步骤 `scope` 与组织授权协同**：当步骤使用 `self_organization` / `self_subtree` / `self_descendants` 范围时，要求运行对象声明 `runContract.orgField`，且办理人处于对应的组织树结构中。
- 验收期若仅有管理员账号，可临时将其加入步骤角色（`role-members`），验收后立即恢复，不要永久留权。

---

## 4. 流程 Action 设计约束

一条 N 步流程通常需要 **N+1 个动作**：1 个发起动作 + 每步 1 个办理动作。

函数包结构（`# ontomato-python:2`）、参数规范以及平台统一的 **Action 三步发布闭环（`save -> trial -> publish`）** 请严格遵循 `ontoplato-capability-builder`。此处仅列出流程编排特有的硬约束与本客户端快捷命令：

- 每个动作内嵌 `function`（`operation` 为 `OPERATION_WRITE`，代码以 `function.files` 提交，入口 `main.py` 首行 `# ontomato-python:2`）；发布（`PUBLISHED`）后文件包冻结，要改须新建动作。
- 审批动作必须接受 `run_id`（业务对象 ID）、`decision`（`approved` / `rejected`）、`comment`，并回写业务状态、当前节点与审批人；通过 `submissionCriteria` 判定“当前是否轮到本步骤办理”。
- `approvalMode` 取 `auto | human | twoKeys`；`twoKeys` 当前无双人实现，仅编译为普通 `human` 步。
- **创建型 Action 绑定契约**：创建新业务对象的发起动作不应声明 `target`（`target` 仅用于既有对象的更新/审批动作，声明后会在执行前校验目标对象已存在且可读），必须 `print(json.dumps({...}, ensure_ascii=False))` 并返回 `targetClass` 与 `run_id`（或 `id`），供 Praxis 自动绑定新业务对象；仅返回 `{"completed": true}` 会导致后续 `$business.*` 派单和审批全部断链。
- **声明参数全部必填**：`function.parameters` 中声明的每个参数都是必填，Python 中的 `or 默认值` 不能将其变为可选。人工 WorkItem 办理无法临时补声明参数，页面流程须通过节点输入预先绑定，或省略声明由脚本内部生成。
- **申请单与任职/事实历史分离**：岗位、职称、职务晋升等审批不得在发起时预写历史事实表（如 `tech_gwdj` 仅保存真实生效的现任与历任记录），应单独建申请类（如 `tech_gwdj_apply`）作为 `runClassName`，在最终审批通过的 Action 中再关闭旧历史并新增真实现任记录；规则派单绑定申请类字段（如 `$business.target_hj_dj`）。
- **Action 内调用 Praxis**：必须使用运行时注入的 `query_runtime` 中 `praxis_*` 脚手架，严禁手写端口或拼接 URL，严禁把 `ONTOMATO_CALLER_TK` 声明为参数或输出到业务对象与日志中。承办主体参数须传 `praxis_step_candidates()` 返回的 `principal`（通常为 `loginCode`）。沙箱试跑携带真实调用人 token，调用 Praxis 可能产生外部副作用，重试前先按业务 ID 查重。完整函数契约见[Action 中的 Praxis 脚手架](references/praxis-helpers.md)。

本客户端执行的 Action 三步闭环命令（各闸门与拒码详述见 `ontoplato-capability-builder`）。试跑和发布会自动备好解释；生成失败时这一步报出原因。

```bash
node <this-skill>/scripts/client.mjs actions
node <this-skill>/scripts/client.mjs action-save ./action.json                     # 1. 存草稿（新建省略 id）
node <this-skill>/scripts/client.mjs action-trial <actionId> @trial-payload.json   # 2. 沙箱试跑（POST /action/trial）
node <this-skill>/scripts/client.mjs action-get <actionId>                         #    核对 trialStatus=passed
node <this-skill>/scripts/client.mjs action-publish <actionId>                     # 3. 发布（POST /action/setStatus）
node <this-skill>/scripts/client.mjs action-retire <actionId>                      # 退休置为 UNUSED（不删）
```

---

## 5. 编排固定流程（Workflow）

### 5.1 先定七项业务决策

1. **运行对象**：单次流转承载什么业务单据（如 `leave_request`）→ 事实层类 + 主键 + 业务字段。
2. **`runContract`**：单号 / 当前节点 / 状态 / 负责人在运行类上的字段映射。
3. **节点与迁移**：哪些节点、每个节点是 `service/human/agent` 哪一种 performer、允许的 outcome 与默认分支是什么。
4. **每步角色**：使用域内已有 `roleName` 作为步骤 `roleCode`。
5. **授权范围（`scope`）**：`all` / `self_organization` / `self_subtree` / `self_descendants` / `initiated_by_self` / `assigned_to_self`。
6. **参与者与完成策略**：单体、角色全员、任意一人、法定人数、按记录展开还是按上游产出展开；同时决定 `caseScoped` 是否收紧到当前承办人。
7. **提交要件**：发起必填项与由平台/脚本自动计算的字段。

### 5.2 `runContract`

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

### 5.3 运行图、授权投影与 `caseScoped`

`definition` 是 Praxis 实际运行的 canonical v2 图；`steps` 是当前激活、角色授权和管理页所需的兼容投影。新编排优先写 `definition`，并保留语义一致的 `steps`。

`TaskNode` 的核心字段：

- `performer`：`human | service | agent`
- `actor`：`expansion / multiplicity / eligible / dispatch / selector / timing`
- `agent`：`performer=agent` 时必填的 Agent ID、指令、输出模式和超时
- `executionIdentity`：服务或 Agent 使用的真实执行身份
- `completionPolicy / joinPolicy / emptyPolicy`：多主体与并行汇合规则
- `authorization`：`roleCode / scope`
- `input / inputBindings / locked / caseScoped / wait`
- 图级 `startNode` 与 `transitions[]`，transition 可含声明式 `guard`

多人完成同一件事时先看[多主体完成策略](references/examples/multi-actor.md)：`expansion` 决定谁产生工作项，`completionPolicy` 决定全员/任一/法定人数，selector 不承担这个职责。Workflow 与 Agent 的组合见[Workflow 与 Agent 示例](references/examples/workflow-agent.md)。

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
  - 候选人解析由数据引擎 `POST /workflow/candidates` 直接按当前生效版本步骤的 `roleCode` 实时解析域内角色成员，不再依赖 `/workflow/grants`，因此 `caseScoped=true` 搭配 `rule|agent` 无需额外补普通角色授权。
- **`inputBindings` 与 `locked`**：`inputBindings` 从 Case `payload` 映射值写入 Action 参数；`locked` 列出的字段始终以 Case 为准，调用方不可覆盖。Run 仅在临时流程或至少含一个 `caseScoped` 步骤时自动创建 Case。
- **`invocationMode`**：当前唯一可执行模式为 `manual`；`automatic` 虽可保存编译，但人工步骤运行时会明确拒绝，固定步骤会忽略该字段。

### 5.4 保存草稿、激活、失效与删除

```bash
node <this-skill>/scripts/client.mjs wf-save @workflow.json
node <this-skill>/scripts/client.mjs wf-query <workflowId>
node <this-skill>/scripts/client.mjs wf-activate <workflowId>
node <this-skill>/scripts/client.mjs wf-deactivate <workflowId>   # 回收该版本授权，保留定义与记录
node <this-skill>/scripts/client.mjs wf-delete <workflowId>       # 仅草稿/已失效流程可删
```

- `wf-save` 保存为 `DRAFT`，**不授予任何权限**；只有 `wf-activate` 才冻结新版本号、落授权、追加 `Activated` 事件并生成待办/详情 MetricView。
- **严禁忽略 `activationNotes`**：为空表示两个查询均已生成；非空说明生成失败或受限，必须排查处理。
- 重复激活未改动的步骤会递增版本号并重发授权，不要将其当作重试手段。更新定义应修改草稿后重新激活；生效中的流程不可直接删除，必须先 `wf-deactivate`。

### 5.5 Case 型临时流程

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

---

## 6. 配置任务触发（Trigger）

任务触发支持定时、手动和事件三种入口。定时 Trigger 可按指令运行智能体（唯一路径：`activation.kind="application"`、`id="agents"`、`formRevision="agents-v1"`，`values` 含 `agentId` 与 `instruction`，切勿用 `agentMailbox` 创建定时智能体任务）、运行其他应用能力、启动 Workflow 或执行 Action；事件 Trigger 支持 HTTP、Kafka、RabbitMQ、ActiveMQ 和平台领域/Agent 信号。先通过 `trigger-targets` 获取当前域可用目标 ID，再读[Trigger 与 HTTP/MQ 示例](references/examples/trigger-ingress.md)：

```bash
node <this-skill>/scripts/client.mjs trigger-targets
node <this-skill>/scripts/client.mjs trigger-create '{
  "title":"每天九点发起巡检",
  "executorId":"<executorMemberId>",
  "content":{
    "source":{"kind":"schedule"},
    "activation":{
      "kind":"workflow",
      "id":"<workflowId>",
      "requester":"<businessRequester>",
      "inputs":{},
      "variables":{}
    }
  },
  "frequency":{"kind":"daily","time":"09:00"},
  "timeZone":"Asia/Shanghai",
  "notifyEmail":null
}'
node <this-skill>/scripts/client.mjs trigger-get <triggerId>
node <this-skill>/scripts/client.mjs trigger-status <triggerId> PUBLISHED <revision>
node <this-skill>/scripts/client.mjs trigger-run <triggerId>
node <this-skill>/scripts/client.mjs trigger-history <triggerId> [runId]
```

- `trigger-create` 默认保存待审，加 `--publish` 可直接发布启用；作者以自己身份调用本人有权目标时可直接发布，指定他人作为 `executorId` 发布需管理更改权限。
- 仅已发布、启用且未被系统暂停的定义会按时或订阅事件执行；到点/收到事件时以 `executorId`（缺省为创建人）作为 Trigger 执行身份，`activation.requester` 保留业务申请人身份。手动 `trigger-run` 按操作者自身身份执行。
- 事件 Trigger 必须使用 `source.kind="event"` + `frequency.kind="event"`；`orderingKey` 指向 CloudEvent `data`，`maxConcurrency` 限制同一 Trigger 的活跃 Run。HTTP 事件投递到 `/platform/triggers/{id}/events`，MQ 事件体必须是一条完整 CloudEvents 1.0 JSON。
- 修改定义用 `trigger-update <triggerId> <json>`（携带最新 `revision`）；删除用 `trigger-delete <triggerId> <revision>`。启动流程后的审批与执行进度按 `trigger-history` 中的 `executionDetails.workflowRunId` 到 Praxis 查看。

---

## 7. 验收（必须完成）

### 7.1 静态验收

```bash
node <this-skill>/scripts/client.mjs verify <workflowId>
```

检查项包括：`status=ACTIVE`、`version>=1`、canonical `definition` 存在且 schema 为 `ontomato.workflow.v2`、节点 ID 唯一、`startNode` 与 transition 端点有效、每个节点有合法 `capability/performer/completionPolicy`、human 节点有 `actor`、Agent 节点有 `agent.id/instruction`、`actor` 的 expansion/multiplicity/dispatch/selector 组合合法（含 `actors` 必须 `assign`）、`steps` 授权投影非空；声明 `runContract` 时当前生效版本对应的“我的待办（`pending`）”与“单据详情（`detail`）”两个已发布 MetricView 均已真实生成。投影层另核对每步 `roleCode` 有成员、`actionId` 非空、兼容 `invocationMode=manual`、`actorPolicy` 完整（`rule` 含 `metricViewId/metricRevision`，`agent` 含 `agentId` 与必填 `executionPrincipalId`）。任一项失败必须先修正定义。

### 7.2 动态验收与域开通核对

新域先使用**该域的管理员/成员凭据**确认 Praxis 自动开通完成（返回 `ok=true` 后再配双源与动态验收；404 时等待重试并排查日志，不要改环境变量或重启 Praxis）：

```bash
node <this-skill>/scripts/client.mjs domain-praxis-check <domainId>
```

再切换至 `ontoplato-workflow-operator` 用各步骤角色真实账号完成动态验证：

1. 发起人执行发起动作并验证返回 `targetClass` 与 `run_id` / `id`；
2. 用 `run-status` 核对 `nodes[]`、`workItems[]`、`transitions[]`；真人办理优先走 `POST /runs/:runId/work-items/:workItemId/decide`，Agent 等输入走 `answer-item`，固定服务节点由对应执行主体 `tick`；
3. **必须覆盖反面用例**：非当前 WorkItem 重复执行、无授权人员执行（`notGranted`）、`caseScoped` 同角色非承办人直接执行（未授权）、驳回（对应 outcome 与状态正确且停止错误分支）；
4. 多主体场景至少覆盖 `all`、`any` 或 `quorum` 中与业务实际相同的一种，核对剩余 WorkItem 的取消/保持行为；
5. 任务触发用 `trigger-run` + `trigger-history`；HTTP/MQ 再核对 Trigger Run 的 `trigger`、Workflow Run ID 和 `variables.event` 载荷。

---

## 8. 命令速查

| 命令 | 作用 |
| --- | --- |
| `login / me / me-full / ping` | 认证检查与环境探活 |
| `domains / domain-create / domain-praxis-check [domainId]` | 域管理（建域须显式传 `adminPassword`）与 Praxis 开通核对 |
| `schema-overview / capability-map` | 本体概览与概念能力图谱 |
| `object-type-* / attribute-* / relationship-*` | 事实层对象类型、属性、关系维护 |
| `knowledge-search` | 查业务知识（写入走 `ontoplato-knowledge-governance`） |
| `metric-* / function-*` | 指标视图与函数维护；首次发布指标视图用 `metric-set-status <id> PUBLISHED [--access self\|domain\|policy:<policyId>]`，默认 `self`（仅自己），受众由用户决定（`policy:<policyId>` 需具备「权限与策略管理·更改」），之后再发布不带 `--access` |
| `skills / skill-files / skill-import / skill-export / skill-delete` | 域技能包维护 |
| `business-config / datasource-multi / praxis-multisource-save / praxis-multisource-check` | 业务配置与双源账本配置核对 |
| `subjects / users / org-* / member-* / position-* / grant-* / roles / role-* / posts / post-* / management-catalog / data-permission-*` | 治理层快捷入口（完整规范见 `ontoplato-permission`） |
| `actions / action-get / action-save / action-trial / action-reexplain / action-publish / action-retire` | Action 管理与三步闭环（权威规则见 `ontoplato-capability-builder`） |
| `wf-save / wf-query / wf-activate / wf-deactivate / wf-delete / wf-grants / wf-access` | Workflow 编排、激活与授权查看 |
| `trigger-list / trigger-get / trigger-targets / trigger-create / trigger-update / trigger-status / trigger-run / trigger-history / trigger-delete` | 任务触发维护与运行记录 |
| `verify <workflowId>` | 流程静态验收 |

所有写命令均支持 `--dry-run`。管理员客户端不提供 `run`，日常执行请使用 `ontoplato-workflow-operator`。

---

## 9. 关键约束与安全红线

- **不要把真实密码、token 或 API Key 写进技能文件、日志或对话**；一律通过环境变量注入。`datasource-multi` / `praxis-multisource-save` 的 dry-run 会遮蔽常见密码字段，生产回执仍按敏感信息处理。
- 组织、角色、授权与流程均为**真实域数据**：删除、失效或临时赋权验收前须确认，验收后及时恢复。
- `Action` 发布后代码冻结；`Workflow` 保存为草稿不授权，激活后生效；生效中流程须先 `wf-deactivate` 才能删除。
- 建域时须在 `domain-create` 中显式传入 `adminPassword`（脚本拉取实例公钥加密传输），平台不再设置固定默认密码。
- `caseScoped` 节点与 Case 专属 Action 绝不通过补角色级直接授权“放行”；只能由当前承办人对当前 WorkItem 通过 `decide-item` 执行。
- 跨源不能 JOIN；保存 `multiSource` 后直接验收全部 13 个账本视图与 21 条 Praxis 本体关系（Workflow v2 主链为 `node_instance/node_transition/work_item/artifact`，Agent 执行看 `agent_execution_request/agent_mailbox_item`，勿沿用旧 5/7 视图清单）。
