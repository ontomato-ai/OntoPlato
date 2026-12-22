# 业务办理命令与回执

## 连接方式与前置条件

- 运行环境需具备 Node.js 24+（脚本只使用 Node 内置模块），且目标 OntoPlato 服务与 Praxis 已启动、当前账号在目标域内拥有有效身份。
- `<this-skill>` 表示技能目录。命令示例可从工作区根目录运行。`run`、`dsl` 等接受内联 JSON 或 `@file.json`。
- 端点配置（基于平台前端基础地址 `ONTOMATO_URL` / `<envUrl>` 如 `http://host:3000`，缺省时回退读取当前目录或技能目录 `application.yml`）：
  - `ONTOMATO_ONTOLOGY_URL`（或 `OA_BASE`）：数据引擎入口，默认 `<envUrl>/api/data-query`；
  - `ONTOMATO_PRAXIS_URL`（或 `PRAXIS_BASE`）：Praxis 产品统一鉴权入口，默认派生为 `<envUrl>/api/praxis`（脚本会自动从当前登录用户获取 `domainId`，无需手工拼接；必须使用目标域成员账号访问该域的 Praxis 接口）；
  - `OA_AUTH`（仅用户名 + 密码模式需要覆盖认证入口时配置）。
- 认证方式（无默认账号；优先级：平台托管回调 `ONTOMATO_EXECUTION_CALLBACK` > 命令行参数 `--token` / `--api-key` / `--user`+`--password` > 环境变量 `ONTOMATO_API_KEY` > `ONTOMATO_TK` > `OA_CODE`+`OA_PASS`+`OA_DOMAIN` > `application.yml`）：
  1. **OntoPlato API Key**：`ONTOMATO_API_KEY`（兼容 `OA_API_KEY`）或 `--api-key <key>`（与平台 token 同等适用于 OntoPlato 与 Praxis 全部读/写操作）；
  2. **平台 token**：`ONTOMATO_TK`（兼容 `OA_TOKEN`）或命令行 `--token <tk>`；
  3. **用户名 + 密码**：`OA_CODE` + `OA_PASS` + `OA_DOMAIN` 或 `--user` / `--password` / `--domain`（客户端登录后自动获取平台 token）。
  - **Praxis 认证口径**：Praxis 全部业务读/写接口（`template`、`runs`、`inbox`、`work-items`、`candidates`、`start`、`tick`、`case` 等）均要求携带当前域成员自己的**平台 token（`tk` / `Authorization: Bearer`）或 OntoPlato API Key（`X-API-Key`）**，不再依赖服务账号密码，且 `inbox` 仅返回当前调用主体自己的待办（跨人查询返回 403）。
- 平台 Agent 运行时会自动注入回调地址与凭据；平台外独立运行时配置环境变量或 `application.yml` 即可，命令完全一致。

```bash
node <this-skill>/scripts/client.mjs me
node <this-skill>/scripts/client.mjs ping
node <this-skill>/scripts/client.mjs praxis-health
node <this-skill>/scripts/client.mjs my-actions
```

## 查找待办、流程或可执行动作

```bash
node <this-skill>/scripts/client.mjs inbox                         # Praxis 账本中属于我的全部待办（唯一待办来源，含流程名/节点名/WorkItem 坐标）
node <this-skill>/scripts/client.mjs my-actions                    # 当前主体可独立执行的已发布 Action 及完整参数
node <this-skill>/scripts/client.mjs workflows "我要请假两天"        # 匹配 ACTIVE Workflow、步骤、角色与 Action
node <this-skill>/scripts/client.mjs template <workflowId>         # 查看冻结 v2 节点、迁移和兼容步骤
node <this-skill>/scripts/client.mjs find "采购审批" [className]    # 在已授权动作中按关键词筛选
node <this-skill>/scripts/client.mjs action <actionId>             # 查看动作完整参数（类型/枚举/说明/logic）
```

- `inbox` 是“我的待办”的**唯一来源**，直接返回当前登录主体在 Praxis 中的全部待办（含 `workflowName`、`nodeName`、`requester`、`actsOn`、`runId`、`workItemId`）。平台生成的“我的待办”指标视图仅供问数与个人看板使用，不是待办命令来源。`inbox` 可能包含 `kind="workItem"`、`kind="agentQuestion"` 和旧固定步骤兼容项；办理优先使用包含 `runId + workItemId` 的 WorkItem。
- `my-actions` 返回当前用户和独立动作候选的标识、名称、说明、状态、审批模式、目标与参数。`find` 只按关键词和可选类名筛选这些候选。
- **严禁靠反复试跑或 `--dry-run` 探测参数**：先从 `my-actions` 或 `action <actionId>` 读取真实参数定义。
- `workItemId` 不是业务对象 ID，也不是 NodeInstance ID。`run_id` Action 参数仍是业务对象 ID。

## 执行独立动作

```bash
node <this-skill>/scripts/client.mjs run act_leave_start '{
  "title":"10月客户拜访",
  "dept":"研发部",
  "days":"2",
  "reason":"客户现场"
}'
```

- 底层调用 multipart `/action/execute`，参数键名与 Action 的 `function.parameters` 对齐；缺参报 `Missing parameter: <name>`（`null` 允许，空串与 `0` 视为真实值）。
- Action 声明 `TYPE_FILE` 参数时，在对话中附带的文件可通过 `--file <path>` 传入；文件顺序按 Action 的文件参数声明顺序绑定：

```bash
node <this-skill>/scripts/client.mjs run action_id '{"space_id":"space-1","title":"Uploaded guide","idempotency_key":"upload-1"}' --file ../inputs/guide.md
```
- 授权、作用域与 `submissionCriteria` 全部由服务端判定，客户端不做二次猜测。
- **仅出现在 ACTIVE 流程 `caseScoped` 节点中的 Action，普通 `run` 会直接返回未授权**——必须走 Praxis `inbox` → WorkItem `decide-item`，绝不尝试补角色授权或绕过 WorkItem actor。
- 常见业务拒绝：非当前回合（前置条件失败）、无权限（`notGranted`）、作用域外（`Action.targetOutsideScope`）、动作未发布/已冻结（`Action.notPublished` / `publishedIsFrozen`）。

## 流程与工作项

### 发起与绑定

```bash
node <this-skill>/scripts/client.mjs start <workflowId> '{"<firstNodeId>":{"title":"10月客户拜访","days":"2"}}'
node <this-skill>/scripts/client.mjs start <workflowId> --no-auto
node <this-skill>/scripts/client.mjs tick <runId>
node <this-skill>/scripts/client.mjs bind <runId> leave_request <业务对象id>
```

固定流程自然语言发起标准链：

1. `workflows "<用户原话>"` 命中唯一最具体的 ACTIVE Workflow；
2. `template <workflowId>` 核对 `nodes[]` 的 performer/actor/completionPolicy、startNode 与首批 WorkItem 生成规则；
3. 从用户原话提取首节点参数，按 `template.definition` 的 `startNode` 调用 `start <workflowId> '{"<firstNodeId>":{...}}'`；只有旧固定步骤模板才用 `s1` 这类兼容 stepRef。`requester` 由当前 token 决定，不能替他人发起；默认自动 tick，`--no-auto` 仅建 Run 后续用 `tick` 推进；
4. 核对返回的 Run 状态。若还需要本人提交发起材料，且请求已涵盖该步骤，只办理匹配的当前项。后续审批交给对应承办人。

绑定与业务事实要点：

- 审批动作的 `run_id` 是**业务对象 ID**（不是 Praxis Run ID）。若创建型 Action 按契约返回了 `targetClass` 和 `run_id`（或 `id`），Praxis 会自动绑定 `actsOn`，无需手工 `bind`；若返回 `{"completed":true}` 且未绑定业务对象，应立即报告流程绑定配置缺陷，不能假装正常继续。
- 晋升/职务变更类申请不预建目标任职历史记录（如发起时创建 `tech_gwdj_apply`，最终聘任通过后再关闭旧历史并写入真实 `tech_gwdj`）。

复核业务对象状态使用 `dsl` 命令（传入标准本体图谱 DSL JSON，不要用 SQL 或简写对象）：

```bash
node <this-skill>/scripts/client.mjs dsl '{"problem":"read record","answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"x","class":"tech_duty","conditions":{"properties":{"field":"id","operator":"=","value":"td-1"}}}]}],"pattern_logic":"and"},"output":{"to_user":true,"fields":[{"as":"id","variable":"x","field":"id"},{"as":"current_step","variable":"x","field":"current_step"}],"limit":{"offset":0,"count":1}}}]}}'
```

### 办理与查看进度

```bash
node <this-skill>/scripts/client.mjs item <runId> <workItemId>
node <this-skill>/scripts/client.mjs decide-item <runId> <workItemId> approve "同意"
node <this-skill>/scripts/client.mjs decide-item <runId> <workItemId> reject "材料不全"
node <this-skill>/scripts/client.mjs assign-item <runId> <workItemId> dept_leader1
node <this-skill>/scripts/client.mjs decide <stepId> approve "兼容旧固定步骤"
node <this-skill>/scripts/client.mjs candidates <stepId>
node <this-skill>/scripts/client.mjs assign <stepId> dept_leader1
node <this-skill>/scripts/client.mjs runs [status] [--mine] [--workflow <workflowId>]
node <this-skill>/scripts/client.mjs run-status <runId>
```

- `decide-item` 调用 `POST /runs/:runId/work-items/:workItemId/decide`。结论字段为 `verdict`（`approve` | `reject`），`decider` 必须与当前凭据所属主体一致。通过或驳回均以决定人身份执行节点 Action 并推进/结束 Run。
- `agentQuestion` 使用 `interaction` 中的问题与选项，有明确答复就直接用 `answer-item <runId> <workItemId> <message> [--option <n>]` 恢复原会话。缺答复时先问用户。
- `decide <stepId>` / `assign <stepId>` 仅为旧的固定步骤兼容接口。只要 `inbox` 项含 `workItemId`，必须使用 `decide-item` / `assign-item`。
- 若审批通过后的下一步为 `fixed` 自动步骤且其执行主体不是当前决定人（例如 `requester`），该步骤不会越权代跑，而是暂停在 `waiting`（`assignedTo` 指向该执行主体），同时出现在 `run-status` 与执行主体的 `inbox`（`decider="fixed"`）中，由该执行主体使用本人凭据执行 `tick <runId>` 继续完成。
- `assign-item` 受组织与改钉规则约束：已钉住的 WorkItem 仅当前承办人、Run 发起人或管理角色可改钉，同角色成员不得抢单。旧兼容 `assign <stepId> --clear` 只用于没有 canonical WorkItem 的旧 Run。
- `runs` 与 `run-status` 均返回 `status`、`templateVersion`、`error`、`endedAt`。发起人查询自己发起的流程进度时可用 `runs --mine` 或 `run-status <runId>`；若流程发布新版本、停用或删除导致旧版在途实例被平台终止，`status` 为 `cancelled`，`error` 会明确记录终止原因（例如“流程已发布新版本 vN，本实例已终止，请按新版重新发起”），应原样告知发起人。
- `run-status` 重点核对：`status`、`error`、`nodes[].status`（`routing` 表示 selector 正在选人）、`workItems[].status/actor/performer/decision/output/error`、`transitions[]` 与 `events[]`。`steps[]` 只作为兼容投影。
- 人工节点可声明处理期限；到期由系统关闭的 WorkItem `status` 为 `timed_out`、`output.outcome` 为 `timed_out`，它不会留在 `inbox` 中，也不能再被办理。查流程进度时用 `run-status` 读取该结果及超时边后的当前节点，不要尝试代办或重试已超时项。

### 承办人和节点完成条件

- **`actor.expansion`**：决定谁产生 WorkItem。`none` 是单工作项，`actors` 按角色成员展开，`items` 按 `start.items` 展开，`outcomes` 按上游节点的产出展开。先看 `itemKey/outcomeKey` 再办理，避免办错行。
- **`dispatch=claim`**：WorkItem `actor=null` 时可被 eligible 主体领取；领取/指派后仅该主体可办理。
- **`selector.kind=rule|agent`**：selector 只产生 `assignedTo`。Agent selector 必须从实时候选中选人并仅返回 `{"assignedTo":"...","reason":"...","evidence":[...]}`，不得直接办理 WorkItem。
- **`completionPolicy`**：`singleImmediate` 单工作项完成即结束；`all` 等全部工作项；`any` 第一项成功后取消其余；`quorum/percentage` 达阈值后取消其余；`manual` 需要显式完成节点。不要用统一“逐步审批”心智处理所有节点。
- **`performer=agent` 与 `waiting_input`**：Agent 节点必须使用 `requester`、`triggerExecutor`、`system` 或声明主体（`{kind:"principal",id}`）作为 `executionIdentity`（发布校验拒绝 `actor`、`itemOwner`、`outcomeOwner`）；缺信息时 WorkItem 进入 `waiting_input`，由对应执行主体在原 Agent 会话或通过 `answer` 接口补充回答。
- **`invocationMode=automatic`**：适用于无需人工决定、由 Agent 或固定服务节点自动执行的工作项。
  需要自动调用人工承办人的 WorkItem 会被运行时拒绝，不要试图用工具模拟它。

## 错误与处理

| 返回 | 含义 | 下一步 |
| --- | --- | --- |
| 401 `未授权访问` / `A platform credential (tk or X-API-Key) is required` | 缺少有效平台凭据或令牌过期 | 重新 `login` 或刷新 `ONTOMATO_TK` / `ONTOMATO_API_KEY` |
| 403 `requested domain does not match` | 请求域与登录用户域不匹配 | 使用目标域成员账号，不要跨域访问 |
| 404 `Domain ... is not served by this Praxis process` | 新域自动开通未完成或失败 | 等待重试并请管理员运行 `domain-praxis-check` 查日志，勿改环境变量或重启 Praxis |
| 403 `The requester is X but the credential belongs to Y` | 身份与凭据不一致 | 使用本人账号，不要代办冒充 |
| 403 `Not eligible to decide` | 当前非本人可决定的 WorkItem | 查看 `inbox` / `item`，交由 WorkItem actor 处理 |
| 403 `Cannot reassign step ...` | WorkItem 已钉给他人且当前主体无改钉权 | 联系当前承办人、发起人或管理员，不要抢单 |
| 403 `notGranted` / `Action.targetOutsideScope` | 当前身份无权执行或目标超出范围 | 说明拒绝原因。如果原任务是流程待办，按 `inbox` 核对承办人。不要自动补权或重试 |
| 400 `Missing parameter: X` | 缺少 Action 必填参数 | 从 `action <actionId>` 核对参数补齐 |
| 400 `preconditions are not met` | 非当前回合或业务状态不满足 | 用 `dsl` / `run-status` 查当前节点与状态 |
| `ValueError at program.py line N` | 动作脚本业务校验拒绝（平台遮蔽自定义异常文本） | 读动作 `logic` 并用 `dsl` 核对是否已有进行中记录、重复单或非法字段，勿盲目重试 |
| 400 `Work item is X` / `Step is X, not waiting` | WorkItem 已完成、已取消、已超时或不是 `available/assigned/waiting_input` | 查 `run-status.workItems[]`，勿重复办理 |
| 409 `duplicate key` | 定时触发同一时刻重复发起 | 视为已点火，查已有 Run |
| `Praxis 连不上` | 产品 `/api/praxis` 入口不可达 | 排查平台代理与 Praxis 服务；独立拉式 Action 仍可用 |
