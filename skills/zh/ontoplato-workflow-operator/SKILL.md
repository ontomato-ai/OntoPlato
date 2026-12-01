---
name: ontoplato-workflow-operator
description: 以使用方主体身份在 Ontomato/Praxis 上办理当前待办：按需求找到自己有权执行的当前 Action 或当前流程步骤，执行一次并重新核对状态；需要一次性流程时创建临时 Workflow。用于「我现在能办什么」「帮我发起/审批当前这一步」「临时搭一条流程」这类任务。
---

# 业务办理

这个技能只做一件事：**以当前登录人的身份，把当前轮到自己的那一步办掉，或者临时搭一条流程。**

它不负责设计公司固定流程、建组织/角色/权限；那是 `ontoplato-workflow-admin` 的事。

---

## 0. 先分清两条执行路径

平台里同时存在两种“推进”方式，它们不是同一件事：

| | Ontomato 拉式 | Praxis 账本 |
|---|---|---|
| 谁决定轮到谁 | Action 的 `submissionCriteria`（状态/节点/负责人） | Run 的 step 状态 + `assigned_to`/`assignee` + 目录 |
| 怎么推进 | 你直接执行那一步的 Action | 你在 `/inbox` 看到 waiting 步，`/steps/:id/decide` |
| 有没有账本 | 没有；业务对象自己记状态 | 有；`workflow_run`/`step_run`/事件 |
| 适合 | 固定流程的日常办理 | 需要审计、待办、审批记录、跨系统触发 |

**不要对同一件事既 `run` 又 `decide`。** 如果这一步已经在 Praxis 的 Run 里，用 `inbox` → `decide`；直接 `run` 会绕过账本，甚至重复执行审批动作。

**一次只执行当前 step。** 先确定当前 `pending`/`inbox` 中属于本主体的那一个 step 及其 Action，只执行该 step 对应的操作。操作成功后立即停止，重新读取业务对象或 Run 状态并向用户报告；不要因为同一条业务对象还有后续节点、或自己可能具有后续 Action 权限，就继续执行下一个 step。后续 step 必须由下一次明确指令、由对应承办主体和当前状态重新发起。

**业务需求的通用路由顺序：**

1. 用户表达的是“提交、推荐、审批、确认、任命、离职、晋升”等业务目的，而不是明确点名一个独立 Action 时，先执行 `workflows "<原话>"`。
2. 只要 ACTIVE Workflow 的流程名、步骤名、角色或 Action 与需求匹配，这件事就属于固定流程，必须走 Praxis：
   - 已有待办：`inbox` / `pending` → `decide`；
   - 尚未创建：`template` → `start` → 对当前首个承办步骤 `decide`。
3. 只有 `workflows` 没有匹配项，或用户明确要求执行一个不属于任何 ACTIVE Workflow 的独立 Action，才考虑 `run`。
4. 不要因为 Action 在 `my-actions` 中缺失就认定“没权限”。`caseScoped` 步骤本来就不会生成角色级 Action 授权，授权发生在具体 Run 的承办步骤上。
5. 命中多个 Workflow 时，按流程名、步骤名、Action 名和当前用户角色选择最具体的一项；仍不唯一时先读候选流程的 `template`，不要猜。

---

## 0.5 被要求办一件具体事时，按这个顺序

1. **先识别业务过程**：把用户原话交给 `workflows "<原话>"`。如果需要办理已有待办，同时看 `inbox` / `pending`。
2. **自己办不了时，不要停在“没权限”**。先看自己的组织子树里谁能办：

   ```bash
   node <this-skill>/scripts/client.mjs org-graph
   ```

   返回：
   - `units`：我的组织及所有下级组织；
   - `members`：这些组织里的主体，以及他们的有效角色；
   - `roles[].capabilities`：这些角色能执行的 Action（含 `name`、`classNames`）；
   - `roles[].canCreateWorkflow`：该角色的策略是否明确允许新建流程。用来筛选候选角色，实际操作由当前主体的权限裁决；
   - `caseClass` / `caseApi`：临时流程单的只读本体类（`workflow_case`）与读取入口。

3. 只有在没有匹配 ACTIVE Workflow、确实需要独立动作或临时 Workflow 时，才用 `find "<需求>"` 找 Action，再看 `action <actionId>` 的参数。**Action 已发布就可以用于临时 Workflow**，不要求当前角色已经持有它。Case 字段类型要与 Action 参数类型一致。
4. 再用 `org-graph` 选目标角色和成员：
   - `roles[].capabilities` 是**当前已授权**的能力，不是可用 Action 的全集；
   - 即使目标角色当前没有该 capability，只要 Action 已发布，也可以把它写进临时 Workflow 的步骤，激活时会落 `role × action` 授权；
   - 用 `roleCode` 填步骤的 `roleCode`，用 `loginCode/id` 选具体办理人。
5. 组装临时 Workflow：
   - 发起步用我有的 Action；办理步用目标角色的 Action；
   - `temp-save` 保存并激活，必要时 `start` 起 Run。
6. 如果没有任何已发布 Action 能覆盖，或Java 拒绝当前主体新建或激活流程：
   - 说明缺的是可执行动作、流程新建权限还是生命周期管理操作权限；
   - 不要伪造能力，也不要用 `/role/getRoleInfoPage`、`/organization/snapshot` 等管理员接口代查。

---

## 1. 身份与授权

- 所有写操作都以**当前 token 的主体**为准：`requester`、`decider`、`assignedBy` 必须与 token 的 loginCode 一致。
- 不能伪造 `operator_id` 假装别人；授权是按 token 背后的账号算的。
- Ontomato 的 Action 授权来自“有效角色 → 岗位 → 权限”，以及“角色 × 动作”的流程授权；Praxis 只判“这一步是不是轮到你”。
- 没有权限时不要重试到成功；读错误信息，按提示去找管理员。

---

## 2. 前置条件

- 平台已起，`GET /health` 成功。
- 你在目标域有一个账号，且被授予了至少一个角色。
- 如果要走 Praxis：Praxis 已起，且该域已开通 ledger。产品默认入口是平台地址下的
  `/api/praxis`；`<this-skill>/scripts/client.mjs` 会从当前登录用户自动取得 domainId 并发送，无需手工拼接。
  域创建后由 Ontomato 自动开通 ledger，不需要新增环境变量或重启服务。superAdmin 跨域操作时才需
  显式传 `--domain <domainId>`。
- 业务对象与账本通过管理员配置的 `multiSource` 分开读取；账本源是只读视图。使用方不修改
  adapter、schema 或 7 个 ledger 类路由。
- 如果要建临时 Workflow：你的账号要有 workflow 保存/激活权限；没有就先用管理员技能。

## 认证（三选一，没有默认账号）

客户端支持三种认证方式：

1. **平台 token**：`ONTOMATO_TK`（兼容 `OA_TOKEN`，`OA_TOKEN` 显式设置时优先）；
   或 `node <this-skill>/scripts/client.mjs login --token ***
2. **Ontomato API Key**：`ONTOMATO_API_KEY`（兼容 `OA_API_KEY`）；
   或 `node <this-skill>/scripts/client.mjs login --api-key ***
3. **用户名+密码**：`OA_CODE` + `OA_PASS` + `OA_DOMAIN`；
   或 `node <this-skill>/scripts/client.mjs login <code> <pass> [domainId]`。

平台 Agent 运行时通常已经注入：

```bash
ONTOMATO_TK            # 当前登录人的平台 token
ONTOMATO_API_KEY       # 使用 API Key 登录时注入（二选一）
ONTOMATO_ONTOLOGY_URL  # 数据引擎地址，作为默认 API 端点
```

`ONTOMATO_CALLER_TK` 只由数据引擎在 Action 运行时内部注入，供 `query_runtime` 的
`praxis_*` 脚手架使用；它不是流程使用方需要配置或传给参数的值。

先确认它们存在，再直接调用：

```bash
env | grep -E 'ONTOMATO_(TK|API_KEY|ONTOLOGY_URL)'
node <this-skill>/scripts/client.mjs me
```

独立运行时（不在平台 Agent 内）可以显式设置；`OA_*` 仍可用作兼容/覆盖：

```bash
export PRAXIS_BASE=http://localhost:8080/api/praxis

# 平台 token（推荐）
export ONTOMATO_ONTOLOGY_URL=http://localhost:8080/api/data-query
export ONTOMATO_TK=<平台 token>

# 或用户名+密码
# export OA_DOMAIN=<域id>
# export OA_CODE=<你的登录名>
# export OA_PASS=<密码>
```

---

## 3. 阶段 0：确认身份与可达

```bash
node <this-skill>/scripts/client.mjs login
node <this-skill>/scripts/client.mjs me
node <this-skill>/scripts/client.mjs ping
node <this-skill>/scripts/client.mjs praxis-health
node <this-skill>/scripts/client.mjs my-actions
```

`my-actions` 是后面所有判断的基础：

- 它取当前主体在域内的有效角色；
- 取所有 `ACTIVE` 流程的 `role × action` 授权，以及手工授予的 Action；
- 只保留 `status=PUBLISHED` 的动作；
- 输出每个动作的来源（`source=process|direct`）、流程 id、版本。

如果没有角色，`my-actions` 会明确说 “This subject holds no role in this domain.”，不要继续猜。

---

## 4. 按需求找“我能办什么”

### 4.1 查找已授权动作

```bash
node <this-skill>/scripts/client.mjs find "我要请假两天"
node <this-skill>/scripts/client.mjs find "审批研发部的采购申请" purchase_request
```

普通业务角色通常没有 `/action/find`、`/action/queryById`，但都有 `/action/queryList`。
客户端用 `/action/queryList` 获取动作定义，再按当前主体的有效授权过滤：

- `my-actions` 直接列出我可执行的动作，并包含参数名、类型、说明、示例、目标对象和业务 `logic`；
- `action <actionId>` 返回当前主体可独立执行的动作参数、目标和审批方式；
- `find` 在已授权动作中做本地文本匹配，不需要额外的 Action 查询权限。

不要通过反复执行 Action 探测参数；先看 `my-actions` 或 `action <actionId>`。

### 4.2 看流程步骤

```bash
node <this-skill>/scripts/client.mjs template <workflowId>
```

模板里的 `setup steps` 是冻结的步骤（`s1`、`s2`…），能看到每步的 `decider`、`assignee`、`capabilityRef`、`executor`。它不包含运行输入。

### 4.3 看平台待办

```bash
node <this-skill>/scripts/client.mjs pending
node <this-skill>/scripts/client.mjs pending 50 --flow <workflowId>
```

`pending` 执行的是管理员激活流程时生成的“我的待办”MetricView：

- 只有声明了 `runContract` 并成功生成查询的流程才有；
- 没有对应 MetricView 时仍会从 Praxis inbox 返回 `actionable` 列表；不要把业务行数量当成唯一账本来源；
- 客户端先读取 Praxis inbox，再只保留当前主体真正可办的 Run target；过滤规则是：
  - `assignedTo` 有值：只有 `assignedTo` 等于当前主体才算；
  - `assignedTo` 为空：当前主体还必须满足该 step 的角色/候选人条件；
  - 不再把“我持有该角色”直接等同于“这条已分配待办属于我”。
- MetricView 行还必须与 inbox 中的 `targetId` 匹配；结果统一为 `items[]`，每项包含 `runId/stepId/stepRef/workflowId/targetClass/targetId/assignedTo/business`。`business` 只是附带详情，查不到时为 `null`；`count` 始终以 Praxis inbox 的可办项为准。

### 4.4 看 Praxis 待办

```bash
node <this-skill>/scripts/client.mjs inbox
```

返回 waiting 步，包含：

```json
{
  "runId": "...",
  "stepId": "...",
  "stepRef": "s2",
  "assignee": "role:DEPT_LEADER",
  "assignedTo": null,
  "capabilityRef": "action:...",
  "input": { "...": "..." },
  "waitingSince": "..."
}
```

- 没有 `assignedTo` 表示池状步骤：按 `assignee` 表达式 + 目录判断你是否属于这个池；
- 目录不可达时只返回钉给你的步骤，不会失败。

---

## 5. 路径 A：Ontomato 拉式执行

### 5.1 执行动作

```bash
node <this-skill>/scripts/client.mjs run act_leave_start '{
  "title":"10月客户拜访",
  "dept":"研发部",
  "days":"2",
  "reason":"客户现场"
}'
```

- 这是 `multipart` 的 `/action/execute`；参数按 Action 的 `function.parameters` 名字给。
- 缺参数会报 `Missing parameter: <name>`；`null` 是允许的，空串和 0 是真实值。
- 动作的 `submissionCriteria` 判定“现在是不是你的回合”；不是就返回前置条件失败。
- 授权、作用域、前置条件都在服务端；客户端不做二次判断。
- 只出现在 ACTIVE 流程 `caseScoped` 步骤里的 Action，普通 `run` 会返回无授权；必须回到 Praxis `inbox` → `decide`。不要通过补角色授权或直接改业务状态绕过当前 `assignedTo`。

### 5.2 按顺序推进

1. 发起人跑发起动作 → 拿到 `run_id`，业务对象进入第一步。
2. 每一步的负责人跑该步动作；每步后核对 `current_node` 和 `status`。
3. 驳回也要走一次：`decision/rejected` 或业务动作的驳回参数 → 状态变驳回且不再前进。

### 5.3 反面用例（必须知道）

- 不是你的回合：重复跑上一步动作 → 前置条件失败。
- 无权限：不持有该步角色的人跑 → `notGranted`。
- 作用域外：目标对象不在授权范围 → `Action.targetOutsideScope`。
- 动作未发布/已冻结：`Action.notPublished` / `publishedIsFrozen`。

---

## 6. 路径 B：Praxis 账本

### 6.1 起一个 Run

```bash
node <this-skill>/scripts/client.mjs start <workflowId> '{"s1":{"title":"10月客户拜访","days":"2"}}'
node <this-skill>/scripts/client.mjs start <workflowId> --no-auto
```

- `requester` 由当前 token 决定，不能替别人发起。
- `inputs` 按模板步骤 id（`s1`、`s2`）分组。
- 默认创建后立即 tick；`--no-auto` 只创建，之后用 `tick <runId>`。

固定流程的自然语言发起必须按这个调用链：

1. `workflows "<用户原话>"` 找到最具体的 ACTIVE Workflow；
2. `template <workflowId>` 确认首个步骤、角色、Action 和参数；
3. 从用户原话中抽取首个步骤需要的业务参数；
4. `start <workflowId> '{"s1":{...}}'` 创建 Run；
5. 从返回的 `s1.stepId` 调 `decide` 办理当前人工步骤；
6. 成功后停止。不要先直接执行该步骤的 Action，也不要因为后续步骤存在就继续审批。

新建 Run 与处理已有待办是两种分支，但都必须以 Workflow 和当前 step 为准。`run` 不是固定流程的发起入口。

### 6.2 绑定业务对象

第一个 fixed 步执行后会创建业务单。审批动作的 `run_id` 不是账本 Run id，而是**业务对象 id**：

```bash
node <this-skill>/scripts/client.mjs bind <runId> leave_request <业务对象id>
```

- 绑定后审批动作才能把 `run_id` 传给业务 Action；
- 没有绑定、步骤输入里也没有 `run_id` 时，引擎会省略该字段，审批动作可能失败；
- 绑定是替换主引用，不追加。

创建型 Action 若在结果里返回 `targetClass` 和 `run_id`（或 `id`），Praxis 会在该步完成后自动绑定 `actsOn`，一般不需要再手工 `bind`。

岗位等级晋升不要预建目标等级记录：

1. 院系负责人对 `s1` 给出 `person_id`（人员 id）、`target_level`（如“专任教师岗位五级”）和意见；系统从该人员唯一现任 `tech_gwdj` 读取当前等级，并创建 `tech_gwdj_apply` 申请。
2. 返回的 `run_id` 是申请 id。后续学术委员会只能走 Praxis 当前待办；规则按申请里的 `target_hj_dj` 派给不同评审人。
3. 人事处聘任通过后，系统关闭原任职历史并新增目标等级历史，再把申请置为已完成。不要把目标等级直接 `insert` 到 `tech_gwdj`。

复核业务对象时，`dsl` 使用平台图谱结构，不是 SQL/简化对象：

```bash
node <this-skill>/scripts/client.mjs dsl '{"problem":"read record","answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"x","class":"tech_duty","conditions":{"properties":{"field":"id","operator":"=","value":"td-1"}}}]}],"pattern_logic":"and"},"output":{"to_user":true,"fields":[{"as":"id","variable":"x","field":"id"},{"as":"current_step","variable":"x","field":"current_step"}],"limit":{"offset":0,"count":1}}}]}}'
```

- 不要使用 `{"query":{"className":...}}`、`{"select":...,"from":...}` 或自行猜字段名。
- 查询返回空或与条件不符时，先检查 DSL 形状；不要把“查询写错”解释成业务对象没有变化。

### 6.3 审批 / 驳回

```bash
node <this-skill>/scripts/client.mjs decide <stepId> approve "同意"
node <this-skill>/scripts/client.mjs decide <stepId> reject "材料不全"
```

- 字段是 `verdict`（`approve|reject`），不是 `decision`。
- `decider` 由当前 token 决定；body 写别人会 403。
- 只有 `status=waiting` 的 human 步可以决定。
- 通过：引擎以决定人身份执行审批 Action，回写业务对象，Run 收口 `completed`。
- 驳回：同样执行 Action（带 `decision=rejected`），然后 step 失败、Run 失败。
- 被拒绝的尝试会写 `step.refused` 事件（审计）。

### 6.4 指派 / 候选人

```bash
node <this-skill>/scripts/client.mjs candidates <stepId>
node <this-skill>/scripts/client.mjs assign <stepId> dept_leader1
node <this-skill>/scripts/client.mjs assign <stepId> --clear
```

- 指派是组织行为：`canAssign(assigner, principal)` 必须通过；不是所有角色都能把人钉到别人头上。
- 只对未执行的 human 步有效；清钉回到声明的池。
- `candidates` 的 `degraded=true` 表示“这个版本没有目录”，不是“这个角色没人”。

### 6.5 查看 Run

```bash
node <this-skill>/scripts/client.mjs runs
node <this-skill>/scripts/client.mjs runs waiting
node <this-skill>/scripts/client.mjs run-status <runId>
```

`RunRecord` 里重点看：

- `status`：`pending/running/waiting/completed/failed/cancelled`
- `steps[].status`：`blocked/ready/routing/running/waiting/done/failed`；`routing` 表示规则或 Agent 正在选承办人
- `steps[].assignedTo`：实际钉给谁
- `events[]`：`run.created`、`step.waiting`、`step.approved`、`step.done`、`step.refused` 等

---

## 7. 临时 Workflow

平台**没有原生的“临时流程”对象**。这个技能用现有生命周期实现：

```
唯一命名的 DRAFT → 激活（拿授权/版本）→ 可选起 Run → 停用 → 删除
```

```bash
node <this-skill>/scripts/client.mjs temp-save '{
  "name":"TMP-客户拜访-20261117",
  "description":"一次性客户拜访审批",
  "runClassName":"visit_request",
  "runContract": { "...": "..." },
  "steps":[
    {"stepNo":1,"name":"提交","roleCode":"EMPLOYEE","actionId":"act_visit_start","actionType":"execute","scope":"all"},
    {"stepNo":2,"name":"领导审批","roleCode":"DEPT_LEADER","actionId":"act_visit_approve","actionType":"approve","scope":"self_subtree"}
  ]
}'
```

默认保存后立即激活；`--draft` 只存草稿。需要立刻起 Run：

```bash
node <this-skill>/scripts/client.mjs temp-save tmp.json --run '{"s1":{"title":"拜访A公司"}}'
```

结束后清理：

```bash
node <this-skill>/scripts/client.mjs temp-clean <workflowId>
```

注意：

- 先跑 `org-graph` 确认目标角色确实具备所需 Action。用 `canCreateWorkflow` 查询候选角色。
- 新建草稿需流程对象的 `CREATE` 权限。编辑已有流程时，由 Java 对实际 `workflowId` 裁决 `EDIT`。激活和停用各自调用生命周期管理操作，由 Java 检查 `workflow.lifecycle.change`。
- **临时流程用完必须 `temp-clean`。** 旧版/非 `caseScoped` 的临时流程激活时会留下 `role × action` 授权，`my-actions` 会一直显示 `allowed`，后续会话会误以为可以直接办理，从而绕过 Case。发现 `allowed` 的来源是 `TMP-` 流程时，先确认它是否还该存在；不该存在就 `temp-clean`。
- `temp-clean` 不会把“停用失败”当成成功继续删除；流程仍是 `ACTIVE` 时命令返回失败，避免删除仍在授权和运行的临时流程。
- 激活会给 `role × action` 落授权；临时流程也会出现在 `workflow/query`、`grants` 里，直到停用/删除。
- `temp-clean` 先失效（回收该版本授权）再删除；已经创建的 Run 模板是冻结的，账本记录不受影响。
- 这不是“无痕流程”：`Activated` 事件、版本号、Run 记录都会留下。
- 如果只想试跑一次、不想留授权，必须显式 `temp-clean`；否则它就是一条普通的 ACTIVE 流程。

---

## 7.5 临时流程单（Case）

临时流程没有业务事实类，环节间的信息由 Case 承载。Praxis 在 run 创建时自动建 Case，`form_schema` 冻结在模板里。

### 建流程时声明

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

- `temporary: true` + `runClassName: "workflow_case"`：不要求业务事实类或 `runContract`。
- `caseScoped: true`：激活时不写 `role × action` 全局授权；执行时只允许 Case 当前 assignee。
- 固定 `execute` 步默认由 `requester` 执行；`roleCode` 只决定授权，不决定执行人。要让部门的人办理，需把步骤做成 human/approve，或等平台支持 `step.executor/assignee`。
- `inputBindings`：Action 参数从 Case payload 取；`locked` 的字段办理人改不了。

### 运行

```bash
node <this-skill>/scripts/client.mjs temp-save tmp.json --run '{}'
# 返回 runId；发起人写 Case
node <this-skill>/scripts/client.mjs case-submit <runId> '{"cpu":2,"memory_mb":8192,"disk_mb":204800,"os":"centos"}'
# 办理人补 host/ip
node <this-skill>/scripts/client.mjs case-fill <runId> '{"host":"dev-02","ip":"192.0.2.12"}'
# 推进（若未自动执行）
node <this-skill>/scripts/client.mjs tick <runId>
# 结束后结案
node <this-skill>/scripts/client.mjs case-close <runId>
```

- `case-submit` 只有 requester 能调；`case-fill` 只有 requester 或当前 assignee；`case-close` 只有 requester 或 assignee。
- Case closed 后自然失效，不再需要 `temp-clean` 才回收授权（本身也没有角色级授权）。
- 读 Case：`node <this-skill>/scripts/client.mjs case <runId>`；`workflow_case` 是它在 Ontomato 的只读本体类，可用 DSL 查询。

---

## 8. 错误语义（按错误做下一步）

| 返回 | 含义 | 下一步 |
|---|---|---|
| 401 `未授权访问` / `A platform token is required...` | 产品入口没有有效平台凭据，或 Praxis 写接口未收到 token | 用 `login`；确认 `tk`/API Key 没有过期 |
| 403 `requested domain does not match` | 请求的 `domainId` 与登录用户所属域不一致 | 普通用户不要跨域；superAdmin 使用目标域 token 或显式跨域能力 |
| 404 `Domain ... is not served by this Praxis process` | 新域尚未完成自动开通，或开通失败 | 等待后台重试；让管理员运行 `domain-praxis-check` 并查 Praxis/datarag 日志，不要改环境变量或重启 Praxis |
| 403 `The requester is X but the token belongs to Y` | body 身份与 token 不一致 | 不要伪造；用本人账号 |
| 403 `Not eligible to decide` | 不是你这一步 | 看 `inbox`/`candidates`，或让有权限的人来 |
| 403 `Cannot reassign step ...` | 步骤已钉给他人，当前主体既不是承办人、Run 发起人，也不是重指派管理员 | 不要通过 `assign` 抢单；联系当前承办人或管理员 |
| 403 `notGranted` / `Action.targetOutsideScope` | Ontomato 授权/作用域拒绝 | 找管理员补角色/组织授权 |
| 400 `Missing parameter: X` | Action 参数缺失 | 按 `function.parameters` 补 |
| 400 `preconditions are not met` | 不是你的回合/状态不对 | 查业务对象当前节点/状态 |
| `ValueError at program.py line N` | 动作脚本的业务校验拒绝；平台会遮蔽自定义异常文本 | 先读动作 `logic`，再用 `dsl` 检查是否已有进行中记录、重复单或字段不合法；不要盲目重试 |
| 400 `Step is X, not waiting` | 已决定/已执行 | 查 `run-status`，不要重复决定 |
| 409 `duplicate key` | 任务触发在同一计划时刻重复发起 | 视为已点火，去查已有 Run |
| `No published pending-items query` | 流程没有生成待办查询 | 检查 `runContract`/`activationNotes`，让管理员重新激活 |
| `Praxis 连不上` | 产品 `/api/praxis` 路由不可达，或 Praxis profile 未启动 | 检查平台入口和工作台代理；现场环境让管理员确认 Praxis 服务，拉式 Action 仍可用 |

---

## 9. 命令速查

| 命令 | 作用 |
|---|---|
| `login / me / ping / praxis-health` | 身份与产品 Praxis 入口可达 |
| `org-graph` | 我的组织子树：下级组织、成员、角色、可执行能力 |
| `subjects / roles` | 域内主体/角色 |
| `my-actions` | 当前主体可独立执行的已发布动作及参数 |
| `workflows [需求]` | 在 ACTIVE Workflow 中匹配流程、步骤、Action 和角色，决定调用链 |
| `action <actionId>` | 已授权动作的完整定义 |
| `find <需求> [className]` | 在已授权动作中查找 |
| `pending [limit] [--flow id]` | 平台待办查询 |
| `template <workflowId>` | 冻结模板 |
| `run <actionId> <json>` | Ontomato 拉式执行 |
| `start <workflowId> [inputs]` | 创建 Praxis Run |
| `bind <runId> <class> <id>` | 绑定业务对象 |
| `inbox` | Praxis 待办 |
| `decide <stepId> approve\|reject [comment]` | 审批 |
| `assign <stepId> <principal\|--clear>` | 指派 |
| `candidates <stepId>` | 候选人 |
| `runs / run-status / tick` | 账本状态/推进 |
| `temp-save / temp-clean` | 临时流程生命周期 |

写命令支持 `--dry-run`。它只在本地打印将要发送的请求，不登录、不访问服务端，也不会执行 Action。
不要把 `--dry-run` 当成参数探测；Action 参数必须从 `action <actionId>` 或动作定义中读取，
业务侧已有状态则用 `dsl` / `pending` 先查清。Action 返回 `ValueError at program.py line N`
时先检查动作 `logic` 和当前业务状态，它可能只是动作里的业务校验拒绝，不一定是程序故障。

---

## 10. 边界

1. **临时 Workflow 不是原生对象**：是 DRAFT→ACTIVE→运行→停用/删除的生命周期；会留版本、授权和事件。
2. **两条待办不自动同步**：`pending`（Ontomato 业务对象）与 `inbox`（Praxis 账本）是两套视图；以业务对象为锚做交叉引用，不要假设数量一致。
3. **一次只办当前 step**：Praxis Run 里的当前步骤用 `decide`，不要再用 `run` 调同一个审批 Action；当前步骤成功后停止，不得连带执行后续 step。
4. **不能替别人办事**：`requester/decider/assignedBy` 必须与 token 一致。
5. **不要抢已分配的待办**：`assign` 只能用于领取无主步骤，或由当前承办人、Run 发起人、管理角色改钉；同角色不代表可以覆盖别人的 `assignedTo`。
6. **产品入口必须鉴权**：产品统一入口是 `/api/praxis/*`，Workbench 会校验平台身份和域；内部
   `:18600` 仅供容器网络和 TriggerScheduler 使用，不得发布到公网。
7. **目录退化**：`degraded=true` 是“没有账户目录”，不是“角色没人”。
8. **跨源不能 JOIN**：业务对象与账本必须两步查。管理员把业务库和 Praxis ledger 配成两个只读/可写路由；使用方不重配数据源。
9. **审批 Action 的 `run_id` 是业务对象 id**：没绑定 `actsOn` 且输入没有 `run_id` 时，字段会被省略，审批动作可能失败。
10. **驳回也会执行 Action**：业务对象必须能处理 rejected 分支。
11. **没有原生双人复核**：`twoKeys` 只编译成普通 human 步。
12. **actorPolicy 不等于执行权限**：`none` 是自行领取；`rule` 由 Praxis 依据 MetricView 自动钉人；`agent` 由 Praxis AssignmentWorker 调用 Agent 选人。无论哪种，最终都必须命中步骤候选集。`invocationMode=automatic` 本轮未实现。
13. **申请与历史分离**：审批中的目标等级、职务写申请对象；只有最终聘任/任命成功后才新增真实历史记录。不能用“目标历史记录已存在”当作发起前置条件。
14. **Case 专属 Action 不可直调**：同角色但未被 `assignedTo` 选中的主体，直调 Action 和 `decide` 都应被拒绝；以接口返回和 Run 当前状态为准，不要寻找第二条写入路径。
15. **创建结果必须绑定业务对象**：创建型 Action 成功后，Run 的 `actsOn` 应指向新对象；若返回 `{"completed":true}` 且没有 `targetClass/run_id`，后续步骤不能假装正常，先报告流程绑定配置错误。
16. **账本模型由管理员维护**：最新 Praxis 可开放 `workflow_run/workflow_case/assignment_request/step_run/approval_decision/model_decision/context_assembly` 7 个只读视图，但使用方只读 Run、Step 和 Case，不直接写账本表。

### 10.1 actorPolicy 的办理方式

- `none/manual`：`assignedTo=null` 时由角色候选取单；`assignedTo` 有值后只由该主体办理。
- `rule/manual`：步骤进入 waiting 前 Praxis 已用 MetricView 解析承办人。`actorPolicy.executionPrincipalId` 是调用 MetricView 的主体；留空时是 Praxis 系统主体。`parameterBindings` 可把 `$run.*`、`$step.*`、`$business.*` 上下文传给 MetricView，因此不同 Run 可以命中不同规则。先检查 `assignedTo`，不要重复调用 `assign`。
- `agent/manual`：Praxis 的 AssignmentWorker 会自动调用 Agent。`actorPolicy.executionPrincipalId` 是创建 Agent session/run 的调用主体；Agent 定义的 `executionUserId` 是 Agent 工具的实际执行用户，两者不要混淆。Agent 收到的结构化 `variables` 包含：

```json
{
  "runId": "<run>",
  "stepId": "<step>",
  "actorPolicy": {
    "mode": "agent",
    "agentId": "<ontomato-agent-id>",
    "executionPrincipalId": "<policy caller user id or loginCode>",
    "instruction": "<自然语言策略>"
  },
  "candidates": [
    {"principal": "leader01", "displayName": "校领导"}
  ]
}
```

当 `variables.operation=propose-workflow-assignment` 时，Agent 只返回 JSON 提案，**不得调用 `assign`、`decide` 或 `run`**：

```json
{
  "assignedTo": "leader01",
  "reason": "候选池唯一校领导且符合组织层级",
  "evidence": ["roleCode=UNIVERSITY_LEADER"]
}
```

Agent 只能从 variables.candidates 中选择。Praxis AssignmentWorker 会再次与实时 candidate set 校验，然后写入 `assignedTo`。Agent 选择不是授权来源。

- `invocationMode=automatic`：当前运行时明确拒绝，Agent 不应尝试用工具模拟 automatic，也不应把 manual 策略偷偷改成自动执行。

---

## 11. 安全

- 不要把密码/token 写进文件或对话；用环境变量。
- 建临时流程、停用/删除前先确认；这些是真实域数据。
- 不要为了“跑通”用管理员账号伪造业务角色；审批记录会留下主体。
