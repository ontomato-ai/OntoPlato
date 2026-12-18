# Praxis × Ontomato 集成开发文档

> 本文只写代码里已经成立的行为。标注「未实现」「没有强制」的地方，是刻意留出的边界，不是遗漏。
>
> **2026-12-08 更新：** Workflow v2 与 WorkItem 是当前运行主路径，完整模型、Agent 承办和
> Trigger 事件入口见 [Workflow v2 运行与集成](./workflow-v2-runtime.md)。本文后续保留的是
> Provider 依赖面和旧 fixed-step 接口细节；新增接入不要按固定线性步骤建模。
> 路径约定：`praxis/...` 指 `apps/praxis/...`，`core/...` 指
> `packages/data-engine-core/src/main/java/io/ontomato/dataengine/...`。

---

## 1. 一句话架构

**Ontomato 定义“谁在什么条件下可以做什么”，Praxis 记录“这一次实际怎么做的”。**

```
Ontomato（语义/业务平台）                 Praxis（执行面）
├── 域、本体、业务库                       ├── Run Ledger（每次执行的账本）
├── Action（能力对象）                     ├── 编译（Workflow → 冻结模板）
├── Workflow（流程定义 + 发布/授权）        ├── 运行状态机（fixed / human）
├── 角色、成员、组织、授权范围              ├── 指派（候选人、钉人）
├── SubjectDirectory（谁在这个域）          ├── 身份校验（问平台“这个 token 是谁”）
├── 任务触发（何时开始）                     └── 调 Action 回写业务对象
└── /api/data-query/*  HTTP 接口
```

责任边界（这是后续开发最需要守住的一条）：

| 事项 | 归属 | 代码位置 |
|---|---|---|
| 业务对象、业务库、业务写操作 | Ontomato | Action 的 function/target |
| Action 能否被执行、作用域、前置条件 | Ontomato | `ActionServiceImpl.run` |
| 流程定义、发布、角色授权 | Ontomato | `WorkflowServiceImpl.activate` |
| 成员、角色、组织范围 | Ontomato | `MemberSubjectDirectory` / `UserPermissionSvc` |
| 一次执行的账本与状态 | Praxis | `ledger.ts` / `engine.ts` |
| 谁可以审批这一步 | 共同：Praxis 判“是否轮到这个人”，Ontomato 判“这个人能不能执行这个 Action” |
| 何时自动开始 | 共同：Ontomato 任务触发定时刻，Praxis 建 Run 并推进 |

**Praxis 不持有业务库连接。** `provider.ts` 的注释和实现都只走 HTTP；它自己的 PostgreSQL 连接只写
`control` 与 `ledger_<domainId>` schema。

---

## 2. 进程、端口与数据拓扑

```
浏览器
  │ :8080
  ▼
gateway（容器）
  ├── /            → workbench :3000（Node）
  └── /api/*       → data-engine :18087（Java，数据引擎）
                         │
                         ├── PostgreSQL :5432 / ontoplato        （平台表 + agent_runtime，可由 POSTGRES_DB 配置）
                         ├── PostgreSQL :5432 / ontoplato_engine （本体、业务配置等，可由 DATA_ENGINE_DB 配置）
                         ├── PostgreSQL :5432 / business         （业务对象）
                         └── HTTP → praxis :18600

praxis :18600（Node/tsx，仅监听 127.0.0.1）
  ├── HTTP → data-engine :18087 /api/data-query/* （读定义、执行 Action）
  ├── HTTP → data-engine :18087 /api/auth/*       （登录、校验 token）
  └── PostgreSQL :5432 / ontoplato                （control + ledger_<domainId>）

data-engine 内的 PlatformScheduler（Java，每秒）
  └── HTTP → praxis :18600 /runs               （带内部 API Key）
```

本地启动：

```bash
# OntoPlato 整栈（Java + workbench + gateway）
cd OntoPlato
export PATH=/usr/local/opt/node@24/bin:$PATH   # 需要 Node >= 24
pnpm dev:up

# Praxis（独立进程；读 apps/praxis/.env）
pnpm dev:praxis
```

Praxis 的环境变量见 `apps/praxis/.env.example`。关键项：

| 变量 | 作用 | 当前默认 |
|---|---|---|
| `PORT` | 监听端口 | `18600` |
| `DATABASE_URL` | 账本库；与平台共用 `POSTGRES_DB`（默认 `ontoplato`） | 必填 |
| `ONTOMATO_BASE_URL` | 平台入口，通常走 gateway | `http://127.0.0.1:8080` |
| `DATA_QUERY_BASE_URL` | 数据引擎私有内网地址，仅用于 `/internal/praxis/*` 后台凭据接口 | 后台派单、Timer 或 Agent 执行时必填 |
| `ONTOPRAXIS_ADMIN_TOKEN` | Ontomato 与 Praxis 间的内部服务凭据（域开通与后台执行主体凭据申请） | 开启自动开通 / 后台执行时必填 |
| `ONTOPRAXIS_SECRET_KEY` | `control.praxis_domain` 敏感字段加密主密钥 | 表驱动模式必填 |
| `ONTOPRAXIS_DOMAIN_REFRESH_MS` | 多实例同步域注册表的间隔 | `3000` |
| `ONTOMATO_DOMAIN_ID` | 可选单域模式（无表驱动域时使用） | 可选 |
| `ONTOPRAXIS_ACTION_DEFAULT_APPROVAL` | Action 没写 approvalMode 时的默认 | `human` |
| `ONTOPRAXIS_REQUIRE_CREDENTIAL` | 全部业务读/写接口是否必须带平台凭据（`tk` 或 `X-API-Key`） | `true` |
| `ONTOPRAXIS_SINGLE_SUBJECT` | 无账户目录版本的唯一主体 | 空 |
| `ONTOPRAXIS_READER_ROLE` / `_PASSWORD` | 单域模式给 Ontomato 读账本的只读角色 | `ontopraxis_reader` / 空 |

产品的统一入口是 `/api/praxis/*`，不是宿主机 `18600`。调用方用 `domainId` 查询参数表达域；
Workbench 从登录态校验它并转换成内部 `X-Ontomato-Domain-Id`，随后转发到容器网络内的 Praxis。
`/health`、`/domains` 和 `/internal/domains/*` 不进入产品路由。域创建后的开通由 Ontomato
异步调用 `PUT /internal/domains/:domainId`，Praxis 写入加密注册表、创建 schema 后立即热加载。

---

## 3. 概念对齐（先统一词）

| Ontomato 概念 | Praxis 概念 | 说明 |
|---|---|---|
| `Workflow`（定义） | `RunTemplate`（冻结模板） | 定义可改；Run 一旦创建就用模板快照 |
| `WorkflowStep` | `step_run.step_ref = s<stepNo>` | 步骤编号决定 id 与依赖链 |
| `Action`（能力对象） | `capabilityRef = action:<uuid>` | 目前唯一支持执行的能力类型 |
| 角色 `roleCode` | `assignee = role:<CODE>` | 定义里写 code，运行时翻译成 roleId 再找成员 |
| 成员 `loginCode` / `id` | `principal` | Praxis 对外用 loginCode，平台内部存 id |
| `RunContract`（业务运行对象） | `actsOn` 引用 | 账本不复制业务字段，只存 `targetClass/targetId` |
| `Trigger` | `run.triggerRef` / `triggerKey` | Trigger 只负责“开始”，不负责“推进” |
| 平台待办（MetricView） | Praxis `/inbox` | **两条独立路径**，见 §11.4 |

两个容易混淆的“状态”：

- **Workflow.status**：`DRAFT / ACTIVE / INACTIVE`，是定义的生命周期。
- **Run.status**：`pending / running / waiting / completed / failed / cancelled`，是这一次执行的生命周期。

`/runs` 和模板预览都用 `provider.workflow` 读取当前已激活的冻结快照。没有已激活版本时返回 404。

---

## 4. 一次执行的完整时序

```
调用方 / Trigger
   │  POST /runs  {workflowId, requester, inputs, assignments, actsOn?}
   ▼
Praxis
   ├─ 1. whoami(token) → Ontomato /api/auth/verify 或 /api/auth/verifyByApiKey，
   │      并校验返回的 domainId 就是本次请求解析出的域
   ├─ 2. /workflow/query {id, status: "ACTIVE"} → 冻结的 Workflow + steps
   ├─ 3. 每个 step: /action/queryById {id} → approvalMode / codeHash
   ├─ 4. compileWorkflow → RunTemplate（s1, s2, …；依赖 s(n-1)）
   ├─ 5. applyInputs：把 body.inputs[sN] 合并进 step.input
   ├─ 6. applyAssignments：读 subjects + grants，校验候选人 / can-assign
   ├─ 7. INSERT _workflow_run + _step_run + _step_depends_on
   │      + control.run_index / control.step_index
   └─ 8. engine.tick(runId)   （body.auto === false 时跳过）
          │
          ├─ fixed 步：POST /action/execute（以 requester 身份）
          │      → 业务对象产生（例如 leave_request）
          │
          └─ human 步：status=waiting，等待决定
   ▼
调用方（可选但通常必要）
   │  POST /runs/:id/acts-on {targetClass, targetId}
   ▼
审批人
   │  POST /steps/:id/decide {verdict: "approve"|"reject", decider, comment}
   ▼
Praxis
   ├─ 在行锁事务里校验：assignedTo / assignee / 目录成员
   ├─ 写 _approval_decision；step 回到 ready，带 decision
   └─ engine.tick：以 **decider** 身份 POST /action/execute
          input = step.input + {decision: approved|rejected, comment, run_id}
          → 审批 Action 回写业务对象（状态/当前节点/审批人）
   ▼
Run 收口：completed（全部 done）或 failed（任一 failed / 驳回）
```

关键事实：

- **fixed 步的执行身份是 `requester`**（`engine.executorOf`）；human 步的执行身份是 **决定人**（`runDecided`）。
- 审批 Action 的 `run_id` 不是账本 Run id，而是**业务对象 id**：
  `step.input.run_id ?? run.actsOn[0].targetId`；两者都没有时字段被删除（`runDecided` 的注释明确说明了原因）。
- 驳回也会执行 Action（带 `decision=rejected`），然后 step 失败、Run 失败。也就是说业务对象必须能处理“驳回”这个分支。
- 整个 `tick` 是同步调用链；`/runs` 默认在返回前就推进到第一个等待点或结束。`auto: false` 只创建不推进。

---

## 5. Ontomato 提供给 Praxis 的接口（Praxis 的依赖面）

所有 `/api/data-query/*` 响应统一是 `{ success, data, message }`；`provider.post()` 会剥掉外壳，失败时抛出
`<path> failed (<status>): <message>`。所有请求都带 `tk` 头（不是 Bearer，除了 Trigger 调 Praxis 时用 Bearer）。

### 5.1 调用方与后台凭据

Praxis 不保存平台用户密码，也不调用 `/api/auth/doLogin`。在线请求只接受调用方提交的
`tk` 或 `X-API-Key`，并由平台实时校验身份与域归属。

无人值守的 Timer、Trigger、Agent 和自动服务节点需要继续按 Run/Step 的执行主体运行时，
Praxis 使用共享的 `ONTOPRAXIS_ADMIN_TOKEN` 调用 data-engine 的私有接口：

- `POST /internal/praxis/step-credential` 按域、流程、发布版本、节点或步骤读取冻结的执行主体。
- `POST /internal/praxis/run-credential` 按域和 Run、Run 加 WorkItem 或邮箱项坐标，读取平台派发记录或本人登记。平台每次签发前确认执行人仍是本域启用成员。
- `POST /internal/praxis/caller-registration` 在直接发起 Run、直投邮箱或提交决定时，把坐标绑定到本次已核验的本域成员。服务令牌用于识别 Praxis，成员身份取自本人的凭据。

两类 Key 均不写入 Praxis 域配置，也不在 worker 间长期缓存。

### 5.2 校验调用方身份

`POST /api/auth/verify`（交互 token）与 `POST /api/auth/verifyByApiKey`（内部 API Key）

```json
{ "tk": "<token>" }
```

返回 `{ success: true, data: { id, loginCode } }`。Praxis 先试 verify，再试 verifyByApiKey。

`whoami` **每个请求都问**，不缓存：平台吊销 token 后必须立刻失效。

### 5.3 读流程定义

`POST /api/data-query/workflow/query`

```json
{ "id": "wf-leave", "status": "ACTIVE" }
```

返回 `{ success: true, data: Workflow }`，其中定义和步骤取自生效快照。没有生效版本时 `data` 为空。

```json
{
  "id": "wf-leave",
  "name": "请假流程",
  "status": "ACTIVE",
  "version": 3,
  "runClassName": "leave_request",
  "runContract": { "className": "leave_request", "stepField": "current_node", "...": "..." },
  "steps": [
    { "stepNo": 1, "name": "提交申请", "roleCode": "EMPLOYEE",
      "actionId": "806f...", "actionType": "execute", "scope": "all" },
    { "stepNo": 2, "name": "部门领导审批", "roleCode": "DEPT_LEADER",
      "actionId": "3fbf...", "actionType": "approve", "scope": "self_subtree" }
  ]
}
```

**当前 WorkflowStep 的实际字段只有**：`stepNo / name / roleCode / actionId / actionType / scope / description`。
`praxis/src/types.ts` 里的 `decider / executor / assignee / input` 是为将来扩展留的可选字段，平台当前**不会**返回它们。
因此：

- 步骤的 `assignee` 由 `roleCode` 派生（`role:<code>`；没有 roleCode 则 `role:any`）；
- 步骤的 `executor` 一律是 `requester`；
- 步骤的 `input` 一律来自调用方 `body.inputs`，不是定义。

### 5.4 读域内主体（管理员目录与流程候选人）

- 管理员目录：`POST /api/data-query/platform/governance/members`，body `{}`（需 `members.read` 管理权限）

```json
{
  "members": [
    { "id": "u1", "loginCode": "rnd1", "displayName": "研发一号", "roleIds": ["r-1", "r-2"] }
  ]
}
```

- 流程步骤候选人（按角色、指定主体或域内任意成员统一入口）：`POST /internal/praxis/step-candidates`（由 Praxis 服务身份调用，不借用办理人的 `members.read` 权限）。
- 产品侧：`MemberSubjectDirectory`，角色是 `UserPermissionSvc.getEffectiveRoleIds` 的**有效角色**（含组织/岗位继承与隐式 `domain_member` 域全员角色）。
- 没有主体目录的域：返回 `degraded: true` 与空候选列表。

### 5.5 读角色-能力授权（roleCode → roleId 的翻译表）

`POST /api/data-query/workflow/grants`，body `{}`

```json
{
  "data": [
    { "roleId": "r-leader", "roleCode": "DEPT_LEADER",
      "capabilityKind": "ACTION", "capabilityId": "3fbf...",
      "workflowId": "wf-leave", "stepNo": 2, "scope": "self_subtree" }
  ]
}
```

Praxis **只用 `roleId` / `roleCode` 的映射**：步骤写的是 code，主体带的是 id，需要一张表把两者对上。
其余字段（capability/workflow/step/scope）是平台授权体系的真相，Praxis 不用它们做授权。

### 5.6 问“甲能不能把工作指派给乙”

`POST /api/data-query/workflow/can-assign`

```json
{ "from": "rnd1", "to": "dept_leader1" }
```

返回：

```json
{ "success": true, "data": { "allowed": true, "reason": null } }
```

- `from` / `to` 可以是 loginCode 或 id，平台内部统一解析成 id（`WorkflowController.subjectId`）。
- 规则来自平台组织模型（`MemberAssignmentAuthority`）：甲的授权根节点向下展开，乙的所属单元必须在范围内。
- 域内没有组织单元时，约束不成立（允许）；有单元但甲没有任何组织授权时，拒绝。
- Praxis 只在 **显式指派** 时调用它（创建 Run 的 `assignments`、`/steps/:id/assign`）；定义里写死的
  `principal:` 不再校验，因为那不是“运行时有人在指派”。

### 5.7 读 Action 元数据

`POST /api/data-query/action/queryById`，body `{ "id": "<uuid>" }`

返回完整 Action，包括：

```json
{
  "id": "3fbf...",
  "name": "请假审批",
  "approvalMode": "human",
  "codeHash": "sha256:...",
  "function": { "...": "..." },
  "target": { "className": "leave_request", "...": "..." },
  "submissionCriteria": { "...": "..." }
}
```

Praxis 只取 `approvalMode` 和 `codeHash`：

- `approvalMode`: `auto | human | twoKeys`；缺失时用 `ONTOMATO_ACTION_DEFAULT_APPROVAL`。
- `codeHash` 被读入 `CapabilityDescription.compiledHash`，但**当前没有写进模板哈希，也没有在 tick 时比对**。

### 5.8 执行 Action

`POST /api/data-query/action/execute`，**multipart/form-data**：

| 字段 | 内容 |
|---|---|
| `id` | Action uuid |
| `param` | JSON 字符串（参数对象） |
| `file` | 可选，多文件；参数的 `{uploadFile: idx}` 指向序号 |

Praxis 的实现（`provider.execute`）：

```ts
form.append("id", id);
form.append("param", JSON.stringify(input ?? {}));
fetch(`${base}/api/data-query/action/execute`, {
  method: "POST",
  headers: { tk: token, "Accept-Language": "zh-CN" },
  body: form,
});
```

响应：

```json
{ "success": true, "data": { "result": "...", "error": null } }
```

- `data.error` 非空 → Praxis 抛错；
- `data.result` 是字符串时会尝试 `JSON.parse`，解析失败就原样返回；
- HTTP 非 2xx 或 `success:false` → 抛错，step.failed。

**这一步的授权完全在 Ontomato**：`ActionServiceImpl.run` 先查 `capabilityGrants.admission`（角色是否被授予这个 Action），
再按 target 校验作用域（`queries.actionTargetExists`），再跑前置条件（`ActionPreconditionService`）。
Praxis 不复制这些规则；它只负责“以谁的身份调用”。

---

## 6. Praxis 提供给外部的接口（同事开发时的调用面）

Praxis 没有 OpenAPI，下面是 `src/server.ts` 的实际路由与 zod 校验。

### 6.1 `GET /health`

```json
{ "ok": true, "directory": true }
```

`directory` 表示是否加载了 `RoleDirectoryLoader`。

### 6.2 `POST /runs` — 创建一次执行

请求：

```json
{
  "workflowId": "wf-leave",
  "requester": "rnd1",
  "goalText": "可选",
  "triggerRef": "trigger:<id>",
  "triggerKey": "<triggerId>:<epochSecond>",
  "schemaRef": "可选",
  "branchId": "main",
  "actsOn": [{ "targetClass": "leave_request", "targetId": "..." }],
  "inputs": {
    "s1": { "title": "请假-张三", "dept": "研发部", "days": "2", "reason": "..." }
  },
  "assignments": { "s2": "dept_leader1" },
  "auto": false
}
```

- `requester` 必须与 token 的 loginCode/id 一致（`claimedSubject`），否则 403；无 token 且
  `ONTOPRAXIS_REQUIRE_CREDENTIAL=true` 时 401。
- `inputs` 的 key 是**模板步骤 id**（`s1`、`s2`……），不是业务参数名。
- `assignments` 的 key 也是模板步骤 id；值必须是 principal（loginCode 或 id），不能写 `role:`。
- `auto: false` 只创建不推进；默认创建后立即 `tick`。
- 普通启动带主 `actsOn` 时，按“域 + 工作流 + 业务对象”使用 PostgreSQL advisory lock 串行准入：
  重试只找到一条 Run 就返回该 Run（200）；已有多条绑定同一目标则返回 409，不继续创建或猜测绑定。
  Trigger 派发仍按显式 `runId` 与 `triggerKey` 幂等。
- 预览身份下不能调用，见下方“预览身份”。
- 201 返回完整 `RunRecord`（含 steps/events）。

### 6.2.1 预览身份

平台的口径：预览下，写正式业务数据的、启动或推进一次正式运行的，都拒；放行的只有读，和搭东西的写（存定义、登记、工作区文件）。
流程实例和它的待办本身就是正式业务数据，后续步骤还会执行动作，所以 `/runs`、`/steps` 下的写一律拒：

- `POST /runs`（启动）
- `POST /runs/:id/tick`（推进）
- `POST /runs/:id/case/submit|fill|close`（改案卷）
- `POST /runs/:id/acts-on`（改绑定的业务对象）
- `POST /steps/:id/decide|assign`（审批、改派）

请求带 `X-Ontomato-Execution-Context: preview` 时，在读请求体、解析域、查记录之前返回 422
`{"error":"预览里不执行写操作，动作的对错用动作试跑验","code":"PREVIEW_WRITE_FORBIDDEN"}`，不建 run、不写台账/案卷/步骤、不 tick。
预览发出的请求全部带这个头，平台经 `/api/praxis` 原样转来；读接口不看它，照调用人自己的权限读。

### 6.3 `GET /runs/:id`

返回 `RunRecord`；不存在 404。**无鉴权**（只读）。

`RunRecord` 关键字段：

```json
{
  "id": "uuid",
  "templateRef": "workflow:wf-leave",
  "templateHash": "sha256:...",
  "status": "waiting",
  "requester": "rnd1",
  "triggerRef": "trigger:...",
  "triggerKey": "...",
  "actsOn": [{ "targetClass": "leave_request", "targetId": "..." }],
  "steps": [
    { "id": "step-uuid", "stepRef": "s1", "decider": "fixed", "status": "done",
      "capabilityRef": "action:...", "assignee": null, "assignedTo": null,
      "input": {...}, "decision": null, "output": {...}, "attempt": 1 }
  ],
  "events": [{ "seq": 1, "kind": "run.created", "payload": {...} }]
}
```

### 6.4 `POST /runs/:id/tick`

手动推进。返回完整 `RunRecord`。通常只在调试或 `auto:false` 后使用。

### 6.4.1 `POST /runs/:id/case/submit|fill`

写入 Case 后，若 Praxis 已配置 `ONTOPRAXIS_SECRET_KEY` 和后台 Worker，服务端会在 Run 锁内把
后续推进写入持久化后台队列，并立即返回 Case；Worker 使用加密保存的当前调用人凭据调用引擎。
该队列不依赖进程内内存，运行被取消或进入终态后不再入队，已入队的任务也会被取消流程清理。
客户端不必在 Case 提交后同步调用 `/tick` 等待后续节点执行；显式 `/tick` 仍保留用于调试和人工恢复。

### 6.5 `GET /runs?status=&targetClass=&targetId=&limit=`

列表，最多 200 条。`targetClass/targetId` 只匹配**主引用** `acts_on_class/acts_on_id`（不匹配 `acts_on_refs`）。

### 6.6 `POST /runs/:id/acts-on` — 绑定业务对象

```json
{ "targetClass": "leave_request", "targetId": "4661fc62-..." }
```

- 写主引用 `acts_on_class/acts_on_id`；**不追加** `acts_on_refs`，重复调用是替换。
- 典型用法：第一个 fixed 步创建业务单后，调用方按标题/业务键查到 id，再绑定。审批 Action 的 `run_id` 就来自这里。

### 6.7 `POST /steps/:id/decide` — 审批

```json
{ "verdict": "approve", "decider": "dept_leader1", "comment": "同意" }
```

注意字段是 **`verdict`**，不是 `decision`。

- 只接受 `status=waiting` 的 human 步；否则 400。
- `decider` 必须与 token 一致；否则 403。
- 资格：先看 `assigned_to`（钉人），再看 `assignee`（定义表达式），最后看目录成员。
- 被拒绝的尝试会在**独立事务**里写 `step.refused` 事件（审计）。
- 成功后返回 `engine.tick` 后的完整 Run；审批 Action 已执行、业务对象已回写。

状态码：

| 情况 | 码 |
|---|---|
| 无/无效 token（要求凭据时） | 401 |
| token 与 body 身份不一致 | 403 |
| 指派不合法 / 无资格决定 | 403 |
| 找不到 Run/Step | 404 |
| 唯一键冲突（triggerKey 重复） | 409 |
| 其他参数/状态错误 | 400 |

### 6.8 `POST /steps/:id/assign` — 补钉/改钉

```json
{ "principal": "dept_leader1", "assignedBy": "supervisor1" }
```

- 只对 `blocked / ready / waiting` 的 human 步有效（`ledger.assignStep`），已执行/已失败的步拒绝。
- `principal: null` 清除钉子，回到声明的池。
- 有 `principal` 时：必须 `canAssign(assigner, principal)` 通过，且 principal 在候选集里（若目录有成员）。
- `assignedBy` 必须与 token 一致。

### 6.9 `GET /steps/:id/candidates`

返回：

```json
{
  "stepId": "...",
  "stepRef": "s2",
  "assignee": "role:DEPT_LEADER",
  "assignedTo": null,
  "roleCode": "DEPT_LEADER",
  "candidates": [{ "principal": "dept_leader1", "displayName": "部门领导", "roleIds": ["..."] }],
  "degraded": false,
  "fallback": null
}
```

`degraded=true` 表示“这个版本没有目录”，不是“这个角色没人”。两者都是空列表，含义相反。

### 6.10 `GET /subjects?role=<CODE>`

和 candidates 同类；策略在创建 Run 前用它拿候选人。`role` 省略时返回域内全部主体。

### 6.11 `GET /inbox?assignee=<principal>`

返回该主体能处理的 waiting 步：

- 有 `assigned_to`：只匹配该人；
- 没有钉子：按 `assignee` 表达式 + 目录判断是否属于这个池；
- 目录不可达时降级为“只看钉子”，不失败。

最多扫描 200 个 waiting Run。

### 6.12 `GET /workflows/:id/template`

不创建 Run，直接返回编译后的 `RunTemplate`（含 hash）。用于调试定义是否可编译。**无鉴权**。

---

## 7. 身份与授权的三层

### 7.1 第一层：请求身份（Praxis 的门）

`requireCredential`（默认 true）下，所有写接口（`POST /runs`、`/tick`、`/decide`、`/assign`、`/acts-on`）
必须带 token：

```
Authorization: Bearer <tk>
或
tk: <tk>
```

`claimedSubject` 的规则：

- 没 token → 401；
- body 的 `requester/decider/assignedBy` 与 token 的 loginCode 不一致 → 403；
- 一致（或 body 没写）→ 以 token 的 loginCode 为准。

**读接口不校验**：`GET /runs*`、`/steps/:id/candidates`、`/subjects`、`/inbox`、`/workflows/:id/template`、`/health`。
如果 Praxis 要暴露到 127.0.0.1 之外，必须另加鉴权（见 §14）。

### 7.2 第二层：步骤资格（Praxis 自己的规则）

`ledger.decide` 在**取行锁的同一个事务**里调用 `assertEligible`，顺序是：

1. `assigned_to` 有值 → 必须是这个人；
2. `assignee = principal:<x>` → 必须是 x；
3. `assignee = requester` → 必须是 Run 的申请人；
4. 目录为空或未加载 → **放行**，`mode=single-subject`；
5. `assignee = role:<CODE>` → 取该角色的成员；空成员拒绝；成员不含决定人拒绝。

`mode` 会写进 `step.refused` / 决策事件：

- `assigned`：因为钉给了这个人；
- `declared`：因为定义写死了；
- `directory`：因为这个人确实持有该角色；
- `single-subject`：因为没有目录，约束不成立。

第 4 条是刻意的：域可能没有账户目录，如果把“空集”当失败，所有流程都起不来。

### 7.3 第三层：业务授权（Ontomato 的门）

Praxis 只回答“这一步轮不轮到你”。真正执行 Action 时，Ontomato 还要回答：

- 这个主体是否被授予这个 Action（`CapabilityGrantQuery.admission`）；
- 这个 Action 的作用域是否覆盖目标对象（`ActionTarget` + `GrantScope`）；
- 前置条件是否满足（`ActionPreconditionService`）。

所以一次审批要同时满足两层：

```
Praxis：你是这一步的合法决定人
Ontomato：你这个主体在这个域被授予了这个 Action，且目标对象在你的授权范围内
```

任一层拒绝，业务对象都不会被回写。

### 7.4 执行身份从哪来

| 步骤 | 执行 Action 的主体 | 凭据来源 |
|---|---|---|
| 固定步骤、服务或 Agent 节点的声明主体 | 发布版本的执行主体 | 匹配的在线凭据或 `step-credential` |
| Rule / Agent 选人 | 发布版本的选人主体；未声明时使用当前调用方或 Run 的执行身份 | 声明时使用 `step-credential`，后台按 Run 继续时使用 `run-credential` |
| Trigger 创建 Run 或邮箱项 | 触发器入队快照中的执行人或邮箱执行配置 | 平台派发前生成并保存独立的 Praxis 坐标，重发沿用原坐标；后续按该坐标换钥匙 |
| 普通 Run 的 requester 与 Timer / Agent worker 推进 | 发起 Run 时登记的本人 | 匹配的在线凭据或 Run 坐标；触发 Run 使用平台派发记录 |
| 人工决定 | 同一 WorkItem 或旧步骤的决定人 | 在线使用本人凭据，后台按决定登记换钥匙。缺少登记时工作项失败 |
| 直接投递的 AgentMailbox | 创建邮箱项时登记的本人 | 邮箱项坐标 |

服务和 Agent 节点可选发起人、触发执行人、`system` 或声明的执行主体。平台将 `system` 解析为触发执行人，普通 Run 解析为发起人。以审批人身份回写时，把写入动作配置在审批节点。

Praxis 绝不保存任何平台用户密码、绝不调用 `/api/auth/doLogin`，也不缓存平台 token 或候选人目录。

---

## 8. 编译规则（Workflow → RunTemplate）

`compiler.ts` 是唯一派生 `decider` 的地方。

### 8.1 步骤 id 与依赖

- 按 `stepNo` 升序排序；
- 步骤 id = `s<stepNo>`（缺 stepNo 时用数组下标 + 1）；
- 第 1 步无依赖；第 n 步依赖第 n-1 步（当前是**线性链**，没有并行分支表达）。

### 8.2 decider 派生

| 输入 | 结果 |
|---|---|
| 步骤显式 `decider: "model"` | `model` |
| `actionType = "approve"` | `human`（即使定义写 fixed） |
| Action `approvalMode = human` 或 `twoKeys` | `human` |
| 步骤显式 `decider: "human"` | `human` |
| 其他 | `fixed` |

规则的精神：**流程不能放松 Action 的门**；唯一的额外入口是显式 model 步。

`twoKeys` 目前**没有双人复核实现**，只是被编译成普通 human 步。

### 8.3 assignee / executor

```ts
assignee: decider === "human"
  ? step.assignee ?? (step.roleCode ? `role:${step.roleCode}` : "role:any")
  : undefined,
executor: step.executor ?? "requester",
```

平台当前不返回 `assignee/executor`，所以实际是 `role:<roleCode>` 或 `role:any`，执行身份是申请人。

### 8.4 模板哈希

```ts
normalized = { ref, version, schemaRef, steps }
hash = sha256(JSON.stringify(normalized))
```

`steps` 包含 `id/ordinal/decider/capability/executor/assignee/dependsOn/input`。

**不进入哈希的东西**（重要）：

- Action 的 `codeHash`（`describe` 读了，但没放进模板）；
- 创建 Run 时合并的 `inputs`（`applyInputs` 在编译之后执行）；
- 运行时钉的 `assignedTo`。

这带来两个直接后果：

1. 同一条流程换人不会改变模板哈希（这是设计目标）；
2. Action 代码在 Run 创建后变化，账本不会发现——**没有漂移检测**。

### 8.5 输入合并

```ts
applyInputs(template, inputs):
  for each step: template.step.input = { ...step.input, ...inputs[step.id] }
```

所以 `inputs` 是“步骤级参数覆盖”，不是全局参数。任务触发的 `content.inputs` 由调度器传给流程启动接口。

---

## 9. 指派：从“角色”到“一个人”

三件事刻意分开（`assignment.ts` 的注释就是设计说明）：

| 事项 | 归属 | 实现 |
|---|---|---|
| 指派动作（把步骤钉到某人） | Praxis 产品代码 | `assignment.ts` + `assigned_to` 列 |
| 候选人解析（role / principal / any → subjects） | Ontomato 治理数据 | `/internal/praxis/step-candidates`（服务身份统一解析） |
| 指派策略（负载最小/按从属/轮转） | **调用方 / Skill** | 不在产品里 |

### 9.1 表达式

```text
null / "" / "role:any"  →  any（任何域内主体）
"requester"             →  申请人
"principal:<id>"        →  写死的一个人
"role:<CODE>"           →  该角色的池
"<bare>"                →  当作 principal:<bare>
```

### 9.2 创建 Run 时的解析

`applyAssignments` 对每个 human 步：

1. 如果调用方显式给了 `assignments[sN]`：
   - 必须解析成 principal；
   - 若候选集非空，必须在候选集里；
   - 调 `canAssign(requester, picked)`，不通过则 403；
   - 写 `assignedTo`，`source=explicit`。
2. 否则：
   - `principal:` / `requester` → 直接钉，`source=declared-principal`（不再校验 canAssign）；
   - `role:` 有成员 → **不自动选人**，保持池，`source=role-pool`；
   - `role:` 无成员但域有目录 → 池为空（后面 decide 会被拒）；
   - 域无目录 → 落到 `ONTOPRAXIS_SINGLE_SUBJECT`（可为 null），`source=single-subject`。

**不自动选人**是刻意的：一旦引擎替策略选人，就再也没法换策略。

### 9.3 一个代码事实的边界

`resolveAssignment` 对显式指派的候选校验是：

```ts
if (candidates.length > 0 && !candidates.some(...)) throw ...
```

也就是说：**当角色池为空时，显式指派不会被候选集拦住**（但仍会过 `canAssign`）。  
这可以理解为“该角色暂时没人，但组织上允许把这件事交给这个人”；如果不想要这个口子，需要把条件改成
“只要目录存在（`subjects.length > 0`）就要求候选集包含”。

### 9.4 候选人报告

`/subjects` 与 `/steps/:id/candidates` 返回：

```json
{
  "roleCode": "DEPT_LEADER",
  "candidates": [{ "principal": "dept_leader1", "displayName": "...", "roleIds": ["..."] }],
  "degraded": false,
  "fallback": null
}
```

- `degraded=true`：目录为空（版本退化），不是角色没人；
- `fallback`：无目录版本的唯一主体（`ONTOPRAXIS_SINGLE_SUBJECT`）。

策略侧必须先看 `degraded`，否则会把“没有账户体系”误判成“角色没有成员”。

### 9.5 运行中改钉

`POST /steps/:id/assign`：

- 只对未执行的步骤有效；
- 改钉前校验 `canAssign` + 资格；
- 写 `step.assigned` 事件（含 `assignedBy`）；
- 清钉（`principal: null`）回到池。

### 9.6 Inbox

`GET /inbox?assignee=rnd1` 的语义是“这个人现在能办什么”：

- 钉给这个人的 waiting 步；
- 没有钉子、但按表达式 + 目录属于这个人的 waiting 步。

它**不**读 Ontomato 的待办 MetricView；两条路径见 §11.4。

---

## 10. 运行状态机与事件

### 10.1 步骤状态

```
blocked ──(依赖全 done)──> ready ──(fixed claim)──> running ──> done
                                  │                     └──> failed
                                  ├──(human)──> waiting ──(decide)──> ready ──> running ──> done/failed
                                  └──(model)──> failed（显式未实现）
```

- `claimStep` 只允许 `ready → running`，并 `attempt += 1`；
- 没有重试策略；`attempt` 只是计数；
- `waitStep` 只把 `ready` 且无 decision 的步改成 `waiting`；
- `refreshReadiness` 在每次 step 处理后把依赖满足的 `blocked` 改成 `ready`。

### 10.2 Run 状态

`engine.settle`：

```
有 error / 任一 step failed        → failed
全部 done/skipped                  → completed
有 waiting                         → waiting
有 running/ready                   → running
否则                               → failed
```

最后一种（既没有可运行步，也没有等待/失败）会先置 `failed`，再抛 `Run <id> has no runnable step`。
调用方会看到 400（`sendError` 默认）。

`cancelled` 在类型里存在，但**没有 API 和引擎路径**。

### 10.3 事件

`_run_event` 是只追加表，`seq` 在 `pg_advisory_xact_lock(hashtext(run_id))` 下按 Run 递增。

当前写入的 kind：

```
run.created
run.status
run.acts_on
run.failed
step.waiting
step.done
step.failed
step.rejected
step.approved
step.refused     （独立事务，记录违规尝试）
step.assigned
```

事件是审计与回放的唯一依据；不要把状态只存在业务对象上。

---

## 11. Ontomato 侧的两个“执行相关”机制

### 11.1 Action 的 approvalMode

- 存储：`ActionDao` 的 `approval_mode` 列，合法值 `auto | human | twoKeys`；
- 更新：省略字段时 `COALESCE` 保留旧值（不会意外开门）；
- 读取：`/action/queryById` 返回，Praxis 编译器据此决定 human/fixed；
- **强制**：Java 侧没有第二处读取 `approvalMode` 的代码。真正阻止“未审批就执行”的是 Praxis 的 human 步 +
  Ontomato 的 Action 授权/作用域/前置条件，而不是 approvalMode 本身。

`twoKeys` 没有双人实现，编译为普通 human。

### 11.2 Workflow 发布与授权

`WorkflowServiceImpl.activate`：

1. `validate`；
2. `publishVersion` 冻结版本；
3. 对每个 step 调 `grants.grant(domainId, workflowId, step.roleCode, ACTION, step.actionId, version, step.stepNo, GrantScope.freeze(step.scope, runContract))`；
4. 写 `Activated` 事件；
5. 生成读能力（失败只回 warning，不回滚授权）。

`GrantScope` 的 kind：

```
all
self_organization
self_subtree
self_descendants
initiated_by_self
assigned_to_self
```

后五种需要 `RunContract` 提供对应的字段名（`orgField / initiatorField / assigneeField`），
并在 Action target 的类上存在且启用；否则激活失败。

**Praxis 不参与发布。** 它只读发布后的 Workflow 与 grants。

### 11.3 平台待办查询（MetricView）与 Praxis Inbox 是两条路

- `WorkflowPendingQuery`：Ontomato 用 `RunContract` + 冻结步骤授权，在**业务运行类**上生成“我的待办”查询。
  它读的是业务对象（例如 `leave_request.current_node`），不是 Praxis 账本。
- `GET /inbox`：Praxis 读自己的 `_step_run`，回答“这个账本里等我决定的步骤”。

两者都可能存在，且不自动同步。开发新功能时必须明确用哪一条：

- 要做“业务对象上的待办列表/权限过滤”→ 用 Ontomato 的 pending query；
- 要做“执行账本上的待办/审批动作”→ 用 Praxis `/inbox` + `/steps/:id/decide`。

如果两边都要，必须以业务对象为锚（`actsOn`）做交叉引用，不要假设它们天然一致。

### 11.4 任务触发

任务触发的定义归 Java 平台，存在 `trigger_def`。定义可以按间隔、日、周、月或 Cron 执行动作、启动流程、运行智能体、运维巡检或知识治理。两个入口共用同一张面板。每次手动或到点运行都能在「运行记录」里看结果。

对流程目标，`PlatformScheduler` 经容器网络向 Praxis 的 `POST /runs` 提交工作流 ID、申请人、触发引用和本次运行输入，带上定义所属域和实际执行人的后台凭据。手动运行时申请人是点击者；到点运行按定义指定的执行人和申请人发起。Praxis 按自己的授权规则决定是否接受。

启动成功后，任务触发的运行记录显示「已启动流程」并保存流程运行编号。人工审批、步骤进度和最终结果均从该编号对应的 Praxis 账本读取。启动失败时，失败原因进入任务触发的运行记录。

Task Trigger 与 Workflow 的组合按以下维度覆盖：

| 维度 | 组合 | 语义 |
|---|---|---|
| 调用方式 | 手动 Run Now | 当前操作人成为 Run 的 `requester` 和 `executor`，仍复用 Trigger 定义中的工作流、输入和变量 |
| 调用方式 | Schedule | 到点运行；`requester` 是业务申请人，`executor` 是 Trigger 配置的实际执行人 |
| 事件来源 | Queue | 事件 id 是幂等键；可用 `orderingKey` 保序，用 `maxConcurrency` 限制并发 |
| 事件来源 | HTTP Service | 无队列顺序约束，每个事件创建独立 Run，可并发执行 |
| 事件来源 | Domain Event | 业务对象事件经统一事件入口投递，载荷写入 `variables.event.payload` |
| 事件来源 | Agent Signal | Agent 信号经同一入口投递，用于把 Agent 完成结果接到人工确认或后续流程 |
| 流程入口 | 自动前置 | 首节点可以是 `performer=service` 且 `executionIdentity=triggerExecutor`，再进入人工节点 |
| 流程入口 | 人工前置 | Trigger 只创建 Run；首节点直接是人工待办，不要求先执行服务节点 |
| 执行身份 | `triggerExecutor` | 使用 Trigger 实际执行人的凭据，不复用业务申请人 |
| 业务身份 | `requester` / actor | 申请人、人工承办人和 Trigger 执行人可以分别是不同主体 |

事件载荷由 Trigger 注入为：

```json
{
  "variables": {
    "event": {
      "id": "<event UUID>",
      "payload": {}
    }
  }
}
```

`domainEvent` 与 `agentSignal` 当前使用同一个内部事件投递面，区别在事件生产者和业务语义；不需要额外部署
Kafka、RabbitMQ、Redis 或 SQS 适配器。

---

## 12. 存储：与平台共用一个数据库

### 12.1 结构

Praxis 使用平台主库 `POSTGRES_DB`（默认 `ontoplato`），靠 schema 隔离：

```
ontoplato
├── public / agent_runtime / ...        # 平台自己的
├── control                             # praxis 控制面
│   ├── ledger_domain(domain_id, schema_name)
│   ├── schema_migration(schema_name, name, applied_at)
│   ├── run_index(run_id, domain_id)
│   └── step_index(step_id, run_id, domain_id)
└── ledger_<domainId>                   # 一个域一个 schema
    ├── _workflow_run                   # 基表（写）
    ├── _step_run
    ├── _step_depends_on
    ├── _approval_decision
    ├── _model_decision                 # 表已建，当前无写入路径
    ├── _context_assembly               # 表已建，当前无写入路径
    ├── _run_event                      # 只追加
    └── workflow_run / step_run / approval_decision / model_decision / context_assembly
                                        # 5 个只读视图（给 Ontomato）
```

为什么视图要转换类型：

- `id uuid` → `text`：本体类主键必须是 varchar；
- `jsonb` → `text`：本体没有 json 类型；
- 视图是只读投影，写操作永远走带下划线的基表。

### 12.2 开通一个域

```bash
cd OntoPlato
export PATH=/usr/local/opt/node@24/bin:$PATH
pnpm --filter @ontomato/praxis migrate --domain 429578005950000
```

`scripts/migrate.mjs` 做四件事（可重复执行）：

1. 建 `control` schema 与表；
2. 登记 `control.ledger_domain`；
3. 建 `ledger_<domainId>` 并逐个应用 `migrations/ledger/*.sql`，进度记在 `control.schema_migration`；
4. 如果设置了 `ONTOPRAXIS_READER_PASSWORD`：建/改只读角色，`GRANT CONNECT/USAGE`，
   `REVOKE ALL ON ALL TABLES`，再只授 5 个视图的 `SELECT`。

**没设 reader 密码时不会授权**，Ontomato 就连不上账本视图。

### 12.3 让 Ontomato 读到账本

在域的业务配置里设置 `multiDataSource`（`/businessConfig/useMultiDataSource`）：

```json
{
  "dataAdapter": "multi",
  "multiDataSource": {
    "dataSources": [
      {
        "id": "business",
        "label": "业务库",
        "adapterType": "postgresql",
        "readOnly": false,
        "connection": {
          "url": "jdbc:postgresql://127.0.0.1:5432/business?currentSchema=public",
          "user": "ontoplato",
          "password": "..."
        }
      },
      {
        "id": "ledger",
        "label": "运行记录（只读）",
        "adapterType": "postgresql",
        "readOnly": true,
        "connection": {
          "url": "jdbc:postgresql://127.0.0.1:5432/ontoplato?currentSchema=ledger_429578005950000",
          "user": "ontopraxis_reader",
          "password": "<ONTOPRAXIS_READER_PASSWORD>"
        }
      }
    ],
    "classes": [
      { "forOntoMap": "workflow_run", "sourceId": "ledger" },
      { "forOntoMap": "step_run", "sourceId": "ledger" },
      { "forOntoMap": "approval_decision", "sourceId": "ledger" },
      { "forOntoMap": "model_decision", "sourceId": "ledger" },
      { "forOntoMap": "context_assembly", "sourceId": "ledger" }
    ],
    "relationships": []
  }
}
```

约束（`MultiDataSourceDefinition` / `ClassRoute` / `MultiDataSourceValidator`）：

- `forOntoMap` 是 `classDef.className`，**全局唯一**，一个类不能路由到两个源；
- `sourceId` 必须存在于 `dataSources`；
- `readOnly: true` 只跳过 namespace 扇出，真正拒绝写的是 adapter；
- 保存前会用新定义 `validateOntoMap`，失败不落库；
- 连接密码支持掩码回填（`ConnectionSecretCodec.keepMaskedMulti`），前端不需要回传明文。

**改完必须重启数据引擎。** 运行中的 Java 进程持有启动时构建的 `MultiDataSourceAdapter` 与连接；
保存配置不会替换它。实测：配置已写入新 URL/新密码后，旧进程仍用旧密码连库，DSL 报
`28P01 password authentication failed`，重启后才会使用新连接。

### 12.4 本体里要有这 5 个类

`workflow_run / step_run / approval_decision / model_decision / context_assembly` 必须作为**本体对象类**存在，
类名与视图名一致，主键 `id` 为 varchar。Praxis 不会自动建类；这是域接入的一部分。

注意：

- `workflow_run.acts_on_refs`、`step_run.input/decision/output` 等在视图中是 **text**，不是结构化 JSON；
- `_step_depends_on` 没有视图，本体看不到步骤依赖；
- `control` schema 不暴露。

### 12.5 跨源不能 JOIN

`MultiDataSourceAdapter` 明确拒绝跨源的图查询与关系。所以“这张单走到哪”是两步查：

1. 按 `workflow_run.acts_on_class/acts_on_id` 找 Run；
2. 再查业务对象。

不要指望一条 DSL 同时命中两类源。

---

## 13. 接入一个新业务流程（操作清单）

以“新单据 `foo_request`，提交 → 主管审批”为例。

1. **建业务类**：`foo_request` 进本体，字段至少包含 `id`、`status`、当前节点/审批人（如果要 `RunContract`）。
2. **建 Action**：
   - 提交 Action：写 `foo_request`，`approvalMode=auto`；
   - 审批 Action：读 `run_id`（业务 id）+ `decision/comment`，写状态/节点/审批人，`approvalMode=human`；
   - 给 Action 配 target 与前置条件（状态、当前节点）。
3. **建 Workflow**：
   - step 1：`roleCode=EMPLOYEE`，`actionId=提交`，`actionType=execute`，`scope=all`；
   - step 2：`roleCode=DEPT_LEADER`，`actionId=审批`，`actionType=approve`，`scope=self_subtree`；
   - `runClassName=foo_request`，`runContract` 指到 `statusField/stepField/assigneeField`；
   - 步骤名必须非空且互不重复（`WorkflowStep.requireDistinctNames`）。
4. **发布**：`/workflow/activate`，这一步才写授权；DRAFT 不产生 grant。
5. **配角色/成员**：给 EMPLOYEE / DEPT_LEADER 配人和组织范围。
6. **开账本**：`pnpm --filter @ontomato/praxis migrate --domain <domainId>`。
7. **配 multiDataSource**：见 §12.3，ledger 源指向平台主库（默认 `ontoplato`）；保存后重启数据引擎。
8. **配 Praxis 环境**：`ONTOPRAXIS_ADMIN_TOKEN`、`ONTOPRAXIS_SECRET_KEY`、
   `ONTOMATO_BASE_URL`。域配置由 Ontomato 建域后写入 `control.praxis_domain`；
   5.0 环境继续用 legacy `ONTOMATO_DOMAIN_ID`。
9. **发起**：

```bash
# 1) 登录拿 token（RSA 加密；可直接复用 praxis/scripts/e2e-client.mjs 的 login）
# 2) 创建 Run
curl -s 127.0.0.1:18600/runs \
  -H 'content-type: application/json' \
  -H "authorization: Bearer $TK" \
  -H "x-ontomato-domain-id: <domainId>" \
  -d '{
    "workflowId":"wf-foo",
    "requester":"rnd1",
    "inputs":{"s1":{"title":"FOO-001","amount":"100"}}
  }'
```

10. **绑定业务对象**（fixed 步成功后）：

```bash
curl -s -X POST 127.0.0.1:18600/runs/<runId>/acts-on \
  -H 'content-type: application/json' \
  -H "authorization: Bearer $TK" \
  -d '{"targetClass":"foo_request","targetId":"<业务 id>"}'
```

11. **审批**（以主管 token）：

```bash
curl -s -X POST 127.0.0.1:18600/steps/<stepId>/decide \
  -H 'content-type: application/json' \
  -H "authorization: Bearer $LEADER_TK" \
  -d '{"verdict":"approve","decider":"dept_leader1","comment":"同意"}'
```

12. **验收**：
    - `GET /runs/<runId>` → `status=completed`；
    - 业务库 `foo_request` → 状态/节点已变；
    - 平台主库（默认 `ontoplato`）的 `ledger_<domainId>` → run/step/decision 行存在；
    - `step.approved` / `step.done` / `run.status` 事件齐全。

要从任务触发自动启动流程，选择 `targetKind=workflow` 和 `targetId=wf-foo`，在 `content` 中填写申请人和流程输入。发布并启用后，调度器到点向 Praxis 提交启动请求。

---

## 14. 扩展开发指南（按“改哪里”组织）

### 14.1 新增业务动作/流程

**不需要改 Praxis。** 在 Ontomato 建 Action/Workflow 并发布即可；Praxis 通过 HTTP 读取。
唯一要保证的是：审批 Action 接受 `run_id/decision/comment` 这组约定参数（`engine.runDecided` 的输入契约）。

### 14.2 新增指派策略

**不需要改 Praxis。** 调用面已经够用：

1. `GET /subjects?role=DEPT_LEADER` 拿候选人；
2. 策略自己选（负载、从属、轮转）；
3. `POST /runs` 的 `assignments: {"s2": "xxx"}` 或 `POST /steps/:id/assign` 把名字传进来。

如果策略需要“按组织从属”选人，Ontomato 已有 `/organization/snapshot`，但 Praxis 目前**没有调用**它；
策略侧自己读，再把结果作为 `principal` 传入。

### 14.3 新增能力类型（MetricView / Function / Skill）

当前 `provider.describe` 只识别 `action:<uuid>`，其他 ref 一律返回默认 approvalMode；`provider.execute` 对非 action 直接抛错。
要扩展：

1. `types.ts` 增加 capability 形状；
2. `provider.describe` 增加分支（读对应元数据）；
3. `provider.execute` 增加执行路径（或新增 provider）；
4. `compiler.deriveDecider` 明确这类能力的审批规则；
5. `ledger` 的 `capability_ref` 是 text，不需要迁移；
6. 补测试（`compiler.test.ts` / `engine.integration.test.ts`）。

### 14.4 Model 步

编译器已经支持显式 `decider: "model"`，但引擎会显式失败：

```
Model steps are not implemented in this round; declare a fixed or human step.
```

要落地，需要：

- 一个 harness（模型调用、工具面、上下文装配）；
- 写 `_model_decision` 与 `_context_assembly`；
- 在 `engine.tick` 增加 `model` 分支；
- 决定 model 步的失败/重试/预算语义。

### 14.5 扩展任务触发

时间条件和运行准入归 Java 的统一调度器。应用目标通过应用目录声明的提供者负责表单、执行和结果。Praxis 拥有工作流运行的创建与推进。

### 14.6 后台凭据

工作流与触发使用身份服务 `UserCredentials` 保存的后台凭据。发布流程时准备声明主体的 Key，本人登记时准备自己的 Key。定时触发到点时，仍在本域启用的执行人可由调度器补发后台凭据。掉出本域或停用的成员无法继续换钥匙。

### 14.7 只读接口鉴权

Praxis 的 GET 接口目前不校验 token（依赖 127.0.0.1 绑定）。如果要跨机暴露：

- 在 `createApp` 加读鉴权中间件（`callerOf` + 允许列表）；
- 或把 Praxis 放在只允许 gateway 访问的内网段；
- `/inbox` 尤其敏感：它按 `assignee` 查询，谁都能传别人的名字。

### 14.8 漂移检测与取消

- **漂移**：模板哈希不含 `codeHash`，`capabilityHash` 从未写入。要做“Action 改了，旧 Run 不许再执行”，
  需要把 `codeHash` 放进模板、在 tick 前比对、不一致则 fail。
- **取消**：`cancelled` 只是类型；需要 `POST /runs/:id/cancel` + `ledger.cancelRun` + 引擎识别。

### 14.9 部署镜像

目前 `packages/praxis` 只有进程与迁移，没有 Dockerfile / compose 服务 / bundle 镜像项。
要作为发布组件，需要：

1. Dockerfile（基于 workspace 过滤安装 + `tsx src/index.ts`）；
2. `deploy/docker-compose.yml` 增加服务（端口 18600、依赖 postgres、env）；
3. `scripts/bundle.mjs` 的镜像列表；
4. 迁移的初始化策略（容器启动前跑 `migrate`，或独立 job）。

这些都需要实际构建验证，本文不宣称已具备。

---

## 15. 已知边界与坑（逐条对应代码）

1. **`approvalMode=twoKeys` 没有双人实现**：只编译成 human。  
   `compiler.deriveDecider` + `ActionDao` 的取值校验是全部事实。

2. **`approvalMode` 在 Java 侧没有第二处强制**：真正拦截靠 Praxis 的 human 步与 Action 授权。  
   不要以为在 Action 上写了 `human` 就自动有审批记录。

3. **每次运行固定版本**：流程重新激活后，新运行采用新快照，已开始的运行继续读取账本中的模板。

4. **模板哈希不含 Action codeHash、运行 inputs、assignedTo**：  
   同流程换人不改哈希（设计目标），但 Action 代码变化不会被发现（缺口）。

5. **`capabilityHash` 永远为 null**：`createRun` 没写；不要用它做一致性判断。

6. **`actsOn` 只有一个主引用**：重复 `POST /runs/:id/acts-on` 是替换；`acts_on_refs` 只在创建时从第 2 个元素起写入；  
   `GET /runs?targetClass=&targetId=` 只查主引用。

7. **审批字段是 `verdict`**：body 写 `decision` 会 400（zod `Required`）。

8. **决定人必须与 token 一致**：这是凭据优先，不是可选校验。Trigger 必须用内部 API Key。

9. **内部 Key 单槽轮换**：见 §14.6；多副本会间歇 401。

10. **所有业务读/写接口均强制鉴权**：`/runs*`、`/steps*`、`/inbox`、`/subjects`、`/workflows/:id/template` 均校验调用方 `tk` 或 `X-API-Key` 并核对域归属；`/inbox` 仅返回当前调用主体自己的待办（跨人查询返回 403）。

11. **空角色池明确拒绝**：当目录未退化（`degraded=false`）且角色无成员时，显式指派与 `decide` 均拒绝，不会静默放行。

12. **`degraded` 不是“没人”**：空目录与空角色都是空列表，含义相反；策略必须先看 `degraded`。

13. **没有 reader 密码就没有授权**：`migrate` 会跳过 grants，Ontomato 连不上视图。

14. **账本视图没有依赖边**：`_step_depends_on` 没有投影；图查询看不到步骤依赖。

15. **跨源不能 JOIN**：业务对象与账本必须两步查。

16. **任务触发使用时间条件**，目标为工作流时由 Praxis 创建运行。

17. **运行记录区分启动与完成**：流程的最终状态以 Praxis 账本为准。

18. **`triggerKey` 重复 → 409**：不会创建第二条 Run；调用方要把 409 当“已点火”。

19. **`run_id` 缺失时审批 Action 可能失败**：没绑定 `actsOn` 且 `step.input.run_id` 也没有时，字段被删除；
    业务 Action 如果强制要求 `run_id`，就会失败。这是“未绑定”的显式表现，不是 bug。

20. **驳回也会执行 Action**：业务对象必须能处理 `decision=rejected`；否则驳回路径会失败在业务侧。

21. **`settle` 可能抛 “no runnable step”**：没有 ready/waiting/running 且未全部 done 时，Run 置 failed 并抛错；  
    调用方看到 400。

22. **`cancelled` 没有 API**：类型存在，路径不存在。

23. **Model 步显式失败**：不会静默阻塞；当前版本不要在生产流程里声明 model 步。

24. **`workflow/query` 的步骤词汇很窄**：只有 `stepNo/name/roleCode/actionId/actionType/scope/description`；  
    `executor/assignee/input/decider` 不在平台返回里。要加，先改 `WorkflowStep` + DAO + 前端。

25. **平台待办与 Praxis Inbox 不自动同步**：见 §11.3；不要假设两者一致。

26. **节点版本**：仓库要求 Node >= 24；本机默认 `node` 可能是 18，所有 pnpm 命令要显式 PATH。

27. **`scripts/e2e-verify.mjs` 是凭据改造前写的**：POST 不带 token，默认 `ONTOPRAXIS_REQUIRE_CREDENTIAL=true` 会 401。  
    复跑前要补 `Authorization`，或临时把 requireCredential 设为 false（仅沙箱）。

28. **Praxis 没有部署镜像/ compose**：见 §14.9。

29. **改多源配置后必须重启数据引擎**：`migrate` 不会改业务配置；换库后要同时更新 ledger 的 URL、
    只读角色密码，并重启 Java 数据引擎。否则旧进程仍用旧连接（典型报错 `28P01 password authentication failed`）。

30. **一个域一个 schema，schema 名由域 id 派生**：`ledger_` + 非字母数字替换为 `_`；  
    域 id 变了就是另一个 schema，不会自动迁移数据。

31. **Agent 提问不停止 Runtime Run，Praxis 主动投影 `waiting_input`**：
    Agent Runtime 的 `needsInput` 按设计不会停止活动 Run。Praxis Provider 现在只要轮询快照中出现
    `pendingQuestions` 就立即返回 `waiting_input`，保存 Session/Run，并暂停 WorkItem；不再等待 Runtime
    进入 `stopped` 才识别问题。

    正式产品入口是“智能体平台”中对应的 Agent 会话：用户从“最近对话”进入原会话，在通用问题面板回答。
    回答只经过 Agent Runtime，不要求产品层知道 Workflow；Praxis 的 waiting reconciler 检测同一 Session
    中对应问题的 `agent-answer`，等待恢复后的 Run 结束，再完成 WorkItem。

    waiting reconciler 只在同时满足以下条件时完成 WorkItem：
    - Session 中没有新的 pending question。
    - 存在 `replyTo` 精确匹配已记录问题的 `agent-answer`。
    - 恢复后的 Agent Run 已 `stopped` 且没有错误。
    - 最新 assistant 输出晚于该回答，避免把提问轮自身的结束文本误当成最终产出。

    专用 answer 和后台 reconciler 都使用 `waiting_input` 条件更新；两者并发时只有一方能完成请求。
    `GET /runs/:id` 的 WorkItem 暴露结构化 `interaction.kind=agentQuestion`、问题内容和原 Agent Session
    引用；`GET /inbox` 将此类 WorkItem 作为 `agentQuestion` 事项返回。

    `POST /runs/:runId/work-items/:workItemId/answer` 保留为 API 级恢复能力，供自动化和故障处理使用；
    产品界面不提供独立的追问列表。Workflow 页面不显示 Agent 追问入口，产品层没有 Workflow 专用路由、
    Session 来源枚举或问题级映射。

    Workbench 的通用面板操作会调用自身 HTTP API。该自调用使用 `WORKBENCH_INTERNAL_URL`，默认
    `http://127.0.0.1:${PORT}`；不能复用面向 Docker Runtime 的 `AGENT_RUNTIME_CALLBACK_URL`，后者在本地
    开发时通常是 `host.docker.internal`，Workbench 自身无法解析。

    2026-12-03 本地验证：Agent 选人、Agent 直接承办、Agent 代办追问、普通 Agent 会话问题面板回答后自动
    收敛、Trigger.executor 首节点、Agent 输出驱动条件路由六个场景均端到端完成；浏览器也通过 Agent
    会话问题面板完成提问展示、回答提交和 Workflow 完成验证。

---

## 16. 调试与验收命令

### 16.1 健康与目录

```bash
curl -s 127.0.0.1:18600/health
curl -s '127.0.0.1:18600/subjects?role=DEPT_LEADER'
```

### 16.2 看模板

```bash
curl -s 127.0.0.1:18600/workflows/wf-leave/template
```

如果这里失败，先修 Workflow/Action，不要急着建 Run。

### 16.3 用 token 走一遍

`apps/praxis/scripts/e2e-client.mjs` 提供 `login(principal)`，它读取环境变量
`E2E_PRINCIPAL_CREDENTIALS` 并做 RSA 加密登录（仅用于本地 E2E 脚本模拟用户登录，Praxis 进程本身不存密码也不登录）。最小脚本：

```js
import { login } from "./scripts/e2e-client.mjs";
const tk = await login("rnd1");
const r = await fetch("http://127.0.0.1:18600/runs", {
  method: "POST",
  headers: { "content-type": "application/json", authorization: `Bearer ${tk}` },
  body: JSON.stringify({
    workflowId: "wf-leave",
    requester: "rnd1",
    inputs: { s1: { title: "TEST-001", dept: "研发部", days: "1", reason: "test" } },
    auto: false,
  }),
});
console.log(r.status, await r.text());
```

### 16.4 看账本

```bash
docker exec <pg容器> psql -U ontoplato -d ontoplato \
  -c "select domain_id, schema_name from control.ledger_domain;" \
  -c "select id,status,requester,acts_on_class,acts_on_id from ledger_429578005950000._workflow_run order by created_at desc limit 5;" \
  -c "select step_ref,status,decider,assigned_to,error from ledger_429578005950000._step_run order by ordinal;" \
  -c "select seq,kind,payload from ledger_429578005950000._run_event order by seq;"
```

### 16.5 验证只读角色

```bash
docker exec <pg容器> psql -U ontopraxis_reader -d ontoplato \
  -c "select count(*) from ledger_429578005950000.workflow_run;" \
  -c "select count(*) from ledger_429578005950000._workflow_run;"   # 应该被拒绝
```

### 16.6 验收“共用数据库”

```bash
# 账本行在平台主库（默认 ontoplato），而不是单独的 ontopraxis 库
docker exec <pg容器> psql -U ontoplato -d ontoplato -tAc \
  "select count(*) from ledger_429578005950000._workflow_run;"
```

---

## 17. 文件索引

### Praxis

| 文件 | 内容 |
|---|---|
| `src/index.ts` | 进程入口：config → pool → ledger/provider/engine → HTTP |
| `src/config.ts` | 环境变量与默认值 |
| `src/provider.ts` | 与 Ontomato 的唯一耦合面（登录/校验/定义/subjects/grants/can-assign/execute） |
| `src/compiler.ts` | Workflow → 冻结模板；decider 派生 |
| `src/engine.ts` | tick、fixed/human 执行、驳回、收口 |
| `src/ledger.ts` | 账本读写、状态迁移、事件、决策事务 |
| `src/assignment.ts` | 表达式、候选人、资格、目录缓存 |
| `src/registry.ts` | 域/ Run / Step → schema 的解析与缓存 |
| `src/server.ts` | 全部 HTTP 路由、身份校验、错误码 |
| `src/types.ts` | 领域类型（Run/Step/Template/Subject/Grant） |
| `migrations/control/001_control.sql` | control schema |
| `migrations/ledger/001_init.sql` | 账本基表 + 5 个视图 |
| `migrations/ledger/002_assignment.sql` | `assigned_to` |
| `scripts/migrate.mjs` | 开域 + 迁移 + 只读授权 |
| `README.md` | 组件说明（本文是它的展开版） |

### Ontomato

| 文件 | 内容 |
|---|---|
| `core/controller/WorkflowController.java` | `/workflow/query|subjects|grants|can-assign|save|activate` |
| `core/service/impl/WorkflowServiceImpl.java` | 发布、冻结版本、写授权、生成读能力 |
| `core/bean/workflow/WorkflowStep.java` | 步骤定义的真实字段 |
| `core/bean/workflow/RunContract.java` | 业务运行对象的投影契约 |
| `core/bean/workflow/GrantScope.java` | 授权范围 kind 与冻结规则 |
| `core/service/CapabilityGrantLookup.java` | 角色→能力授权的查询契约 |
| `core/service/SubjectDirectory.java` | 域内主体契约 |
| `core/controller/ActionController.java` | `/action/queryById|execute` 等 |
| `core/service/impl/ActionServiceImpl.java` | 授权、作用域、前置条件、执行 |
| `core/config/multisource/*` | multiDataSource 定义与校验 |
| `core/controller/BusinessConfigController.java` | `/businessConfig/useMultiDataSource` |
| `core/schedules/PlatformScheduler.java` | 到点扫描、准入与运行结算 |
| `core/schedules/TaskStore.java` | 任务触发定义及运行记录 |
| `core/service/identity/UserCredentials.java` | 执行人的后台凭据 |
| `core/service/sys/impl/MemberSubjectDirectory.java` | 主体与有效角色 |
| `core/service/sys/impl/MemberAssignmentAuthority.java` | 组织范围的指派规则 |
| `core/service/sys/impl/MemberCapabilityGrantQuery.java` | 授权判定 |

---

## 18. 开发前必须问自己的三个问题

1. **这件事的真相在业务对象，还是在执行账本？**
   - 业务状态、审批结果、业务字段 → 业务对象（Ontomato）；
   - 谁在什么时候决定了什么、尝试过什么、失败原因 → 账本（Praxis）。

2. **这个动作需要“定义”还是“一次执行”？**
   - 定义（角色能做什么、何时开始）→ Ontomato Action/Workflow/Trigger；
   - 一次执行（这次谁办、办到哪、结果如何）→ Praxis Run/Step。

3. **权限要在哪一层拦？**
   - “这个人能不能执行这个 Action / 这个对象” → Ontomato 授权 + 作用域 + 前置条件；
   - “这一步是不是轮到他” → Praxis 的 assignee/assignedTo/目录；
   - 两层都要，缺一层就会出现“能点按钮但业务拒绝”或“业务允许但轮不到他”。

---

_本文以代码为准；如果实现变化，先改代码再改这里。_
