# Workflow v2 运行与集成

本文描述当前 Praxis 的流程模型、运行边界和接入方式。Workflow v2 不再把“步骤、承办人、个人待办、
业务执行”压在同一个 Step 上，而是用定义图、运行节点、工作项和迁移共同表达流程。

## 边界

Praxis 负责：

- 从 Ontomato 读取已发布的 Workflow 定义、Action 元数据和成员目录。
- 把发布定义冻结为一次 Run 的模板快照。
- 维护 NodeInstance、WorkItem、NodeTransition、Artifact、Case、Agent 执行和只追加事件账本。
- 校验当前主体是否可办理 WorkItem，再以声明执行身份调用 Ontomato Action。

Praxis 不负责：

- 保存业务库连接或直接写业务对象表。
- 保存平台用户密码。
- 代替 Agent Runtime 执行模型、工具和会话循环。
- 在维护页面编写 Workflow 或 Trigger 定义。

## 定义模型

发布版本的核心结构是 `ontomato.workflow.v2`：

```text
WorkflowDefinition
  variables
  nodes[]
    task | route | end
  transitions[]
  start
  endStates
```

Task 节点表达需要谁做什么、做几份、何时算完成以及产出什么。Route 节点只做条件选择。End 节点结束
正常路径。连续节点和迁移边可表达顺序、条件分支、默认分支、并行分支、汇合、等待、回环和子流程边界。

每个 Task 至少有四个正交维度：

| 维度 | 含义 |
| --- | --- |
| `performer` | `human`、`service` 或 `agent` |
| `eligible` | 谁有资格办理；可以是显式主体、角色、范围、输入项所有者或上游结果所有者 |
| `expansion` + `multiplicity` | 生成一份还是按主体、输入行、上游结果逐项生成多份 WorkItem |
| `completionPolicy` | `singleImmediate`、全部、任一、法定人数或百分比完成 |
| `timeout` | 人工任务的 `afterSeconds` 处理期限；到期后由系统产生 `timed_out` 结果并结束节点 |

常见的用户可见组合是 `single / pool / all / perItem / perOutcome`：

- `single`：指定一个主体，生成一个 WorkItem。
- `pool`：角色池中的候选人有资格，生成一个可领取 WorkItem。
- `all`：范围内每个主体各生成一个 WorkItem，全部完成后节点才完成。
- `perItem`：按 Run 输入行逐项生成 WorkItem。
- `perOutcome`：按上游节点的结果逐项生成 WorkItem。

迁移不是固定依赖链。每条 Transition 可声明结果、优先级、默认标记和声明式 guard。guard 读取 Run
输入、当前节点输出和业务字段；多个非默认无 guard 边表示固定并行分支。无匹配边时走默认边，没有
默认边就明确失败，不猜下一条。

业务 `rejected` 是节点结果，不是 Run 失败。它可以沿回边重新进入前序节点；同一 Run 内会保留上一轮
NodeInstance、WorkItem 和 Artifact，并以事项的 `run_number` 区分业务轮次。

人工任务可声明 `timeout: { "afterSeconds": 300 }`。WorkItem 物化时把绝对期限写入 `expiresAt`；
WaitWorker 到期推进 Run 后，仍未提交的工作项以系统结果 `timed_out` 关闭，所属节点随之以
`timed_out` 完成并沿声明的超时边继续。已提交或已结束的工作项不会被超时覆盖；同一节点因超时结束时，
其余未结束工作项一并取消。声明 `timeout` 的节点必须至少有一条 `outcome: "timed_out"` 的迁移边。
超时不会执行该人工节点的 Action，也不会向 Action 传入 `timed_out` 决定；后续业务补偿由超时边后的节点
处理。超时工作项的 `output` 为 `{ "outcome": "timed_out", "expiresAt": "...", "reason": "..." }`，
可用于迁移 guard。

## 一次运行

```text
Trigger / API
  -> 校验调用方和域
  -> 读取当前发布定义并冻结模板
  -> 创建 Run
  -> 编译 Task / Transition
  -> 生成 NodeInstance 和 WorkItem
  -> 人工等待、服务执行、Agent 执行或定时唤醒
  -> 提交结果并选择后继迁移
  -> 汇合、回环或结束
```

创建 Run 的主要入口是 `POST /runs`。业务可以传入：

- `workflowId`、`requester`、`inputs`、`variables`。
- `items`：供 `perItem` 展开的输入行。
- `outcomes`：供 `perOutcome` 展开的上游结果。
- `actsOn`：关联业务对象坐标。
- `triggerRef` / `triggerKey`：表明由 Trigger 启动，并保留 Trigger executor 与业务 requester 的区别。

普通在线请求中，调用方 token/API Key 必须与声明的 requester 一致。Trigger 启动时，调用方是
Trigger executor；Praxis 保留配置的业务 requester，同时用 executor 完成启动准入。

## WorkItem

WorkItem 是实际进入个人待办、Agent 执行或服务执行的最小单元。主要接口：

```text
GET  /inbox
POST /runs/:id/work-items/:workItemId/decide
POST /runs/:id/work-items/:workItemId/assign
POST /runs/:id/work-items/:workItemId/answer
```

`GET /inbox` 只返回当前调用主体自己的 WorkItem。人工办理必须由当前 WorkItem actor 提交；Praxis
只判断“是否轮到当前主体”，Action 本身的授权、数据范围和前置条件仍由 Ontomato 裁决。

工作项结果写入 Artifact，并由节点完成策略决定节点何时结束。验收节点可以等待同一上游节点生成的
全部 WorkItem，而不要求每个办理人共同编辑一个字段。

## 执行身份

承办主体和执行身份分开：

- `actor` 是业务归属，例如员工本人或任务负责人。
- 在线人工办理使用当前登录人的 `tk` 或 `X-API-Key`。
- Trigger 启动使用 Trigger executor 的身份。
- Timer、后台 Worker、Service 和 Agent 执行按域与主体向平台换取内部凭据。

后台凭据通过 Ontomato 的 `/internal/praxis/*` 内网接口申请，不经过公开网关，不在 Praxis 保存用户密码，
也不作为长期目录缓存。下游暂时不可用时，后台 Worker 记录本次失败并继续后续轮询，单个后台故障不会
让整个 Praxis 进程退出。

## Agent

Workflow 使用 Agent 只有两种业务位置：

1. **Agent 决定承办人。** Agent selector 只能从当前 `eligible` 范围中选择主体，最终 WorkItem 仍由人
   办理。
2. **Agent 承办 WorkItem。** Agent 以发起人、触发执行人、`system` 或声明主体的身份完成节点。后续
   Transition guard 可使用它返回的文本或 JSON。

Agent 缺少信息时进入 `waiting_input`，保存 Agent Session 和 Run 引用。用户在 Agent 原会话回答问题后，
waiting Worker 检测同一 Session 中对应的 `agent-answer`，等待恢复后的 Agent Run 正常结束，再收敛
WorkItem。`POST /runs/:id/work-items/:workItemId/answer` 仍是 API 级恢复入口。

结构化输出接受纯 JSON、代码围栏 JSON 或带前后说明的单个 JSON 对象。依赖结构化输出的流程在结果不合规时
必须失败或等待，不能把自由文本猜成业务结果。

## Trigger 与事件

Trigger 拆成来源和启动目标：

- 来源：`schedule`、`manual` 或 `event`。
- 目标：Action、Workflow、应用能力或 AgentMailbox。

事件入口支持 HTTP、Kafka、RabbitMQ、ActiveMQ、平台领域事件和 Agent 信号。HTTP 与 MQ 统一使用
CloudEvents 1.0：

```json
{
  "specversion": "1.0",
  "id": "stable-event-id",
  "source": "hr-system",
  "type": "employee.review.requested",
  "data": {
    "employeeId": "staff01"
  }
}
```

`id` 是幂等键，`type` 用于订阅过滤，`data` 进入 Run 变量。`orderingKey` 指向 `data` 中的字段路径；
同一值的 Run 保序，不同值可并行到 `maxConcurrency`。MQ 的 broker、队列和凭据属于 Trigger 的
`ingress` 配置，产品提供协议适配器，不部署或拥有外部 broker。

Trigger 维护页面只展示定义、配置、运行历史和启停状态。创建、修改和删除由带 `process_admin` 能力的
Agent 通过 Workflow Admin Skill/API 完成。

## 账本与只读投影

Praxis 使用平台 PostgreSQL，一个域一个 `ledger_<domainId>` schema。运行主表包括：

- `_workflow_run`
- `_node_instance`
- `_node_transition`
- `_work_item`
- `_artifact`
- `_case`
- `_agent_execution_request`
- `_agent_mailbox_item`
- `_run_event`

只读视图供 Ontomato multiSource 查询。当前同步维护 13 个账本视图、13 个本体对象类和 21 条关系。
业务对象上的 `status`、`current_node`、`assignee` 是可选投影，不是流程是否继续的唯一事实。

## 迁移

运行期仅执行 canonical Workflow v2 定义，不解释旧结构；缺少 canonical definition 的流程必须
fail closed，不能伪装成可运行。Trigger 存量升级由平台升级路径统一处理，事件 Trigger 直接按
canonical `event` 与真实 HTTP/MQ ingress 定义配置，Praxis 侧不提供离线迁移脚本。

## 本地验收

无外部依赖的单元测试由各 package 的 `test` 命令执行。真实本地栈使用以下脚本：

```bash
pnpm --filter @ontomato/praxis e2e:univ-local
pnpm --filter @ontomato/praxis e2e:local-business-workflows
pnpm --filter @ontomato/praxis e2e:local-trigger-workflows
pnpm --filter @ontomato/praxis e2e:local-mq-ingress
pnpm --filter @ontomato/praxis e2e:local-agent-workflows
pnpm --filter @ontomato/praxis e2e:local-trigger-ui
pnpm --filter @ontomato/praxis e2e:local-agent-question-ui
```

提交前还要执行全仓 typecheck、lint、tests、Java 契约测试和 Skill build/parity。测试场景已固化为
不依赖外部环境的 mock；真实本地脚本用于发布前联调，不替代可重复的仓库测试。
