# Ontopraxis

OntoPlato 的流程执行面。它把已发布的 Workflow 定义冻结成一次 Run，生成并推进节点实例和工作项，
再通过 Ontomato 的 Action、成员、权限和 Agent Runtime 接口完成业务办理。

当前模型、Trigger 事件入口、Agent 承办和迁移说明见
[`docs/workflow-v2-runtime.md`](docs/workflow-v2-runtime.md)。Provider 依赖面和旧 fixed-step
接口的细节见 [`docs/ontomato-integration.md`](docs/ontomato-integration.md)。

## 当前已实现

- **Workflow v2 定义**：`ontomato.workflow.v2` 用节点、迁移边、条件 guard、默认分支、并行汇合、
  业务回退和回环表达流程。发布版本冻结，已启动 Run 不随后续改版变化。
- **WorkItem 运行时**：节点声明承办范围、展开方式、办理数量和完成策略，运行时分化为一份或多份
  WorkItem。支持单人、角色池、全员、按输入项展开和按上游结果展开。
- **节点与迁移账本**：保存 Run、NodeInstance、NodeTransition、WorkItem、Artifact、Case、
  Agent 执行请求、AgentMailbox 和只追加事件。
- **人工、服务与 Agent 执行**：人工办理使用调用方自己的 `tk` 或 `X-API-Key`；Timer、Trigger、
  Service 和 Agent 的后台执行按域与主体向平台换取内部凭据。Praxis 不保存平台用户密码。
- **Agent 参与**：Agent selector 从 eligible 范围中选人；Agent performer 以发起人、触发执行人、
  `system` 或声明主体的身份直接承办 WorkItem，缺信息时进入 `waiting_input` 并从原 Agent 会话恢复。
- **Trigger 启动**：支持 schedule、manual、event 来源，以及 Action、Workflow、应用能力和
  AgentMailbox 目标。事件入口支持 HTTP、Kafka、RabbitMQ、ActiveMQ 和平台领域/Agent 信号。
- **CloudEvents**：HTTP 和所有 MQ 使用同一个 CloudEvents 1.0 信封；`id` 幂等，`type` 过滤，
  `orderingKey` 保序，`maxConcurrency` 限制同一 Trigger 的活动 Run。
- **多域单实例**：一个 Praxis 进程按 `control.praxis_domain` 热加载站点内全部开通域，每个域使用
  独立 `ledger_<domainId>` schema。
- **只读投影**：Ontomato 通过 multiSource 读取账本视图；当前同步维护 13 个视图、13 个本体对象类
  和 21 条关系。
- **运行期边界**：运行期仅执行 canonical Workflow v2 定义，不解释旧 Workflow/Trigger 结构。

## 进程边界

Praxis 只通过 HTTP/API 与 Ontomato 协作：

```text
Ontomato
  定义、成员、角色、权限、Action、Agent Runtime
          |
          v
Praxis
  Run / NodeInstance / WorkItem / Artifact / Agent 执行 / 事件账本
          |
          v
PostgreSQL
  control + ledger_<domainId>
```

Praxis 不连接业务库，不复制业务数据，不另建系统账号，也不负责 Workflow/Trigger 定义维护页面。
定义由带 `process_admin` 能力的 Agent 通过 Workflow Admin Skill/API 写入；维护页只展示图和运行，
Trigger 页只保留启停。

## 主要接口

统一产品入口是 Workbench 的 `/api/praxis/*`。Praxis 容器端口只在内部网络开放。

```text
POST /runs
GET  /runs
GET  /runs/:id
POST /runs/:id/tick
POST /runs/:id/cancel
GET  /inbox
POST /runs/:id/work-items/:workItemId/decide
POST /runs/:id/work-items/:workItemId/assign
POST /runs/:id/work-items/:workItemId/answer
GET  /workflows/:id/template
POST /agent-mailbox/items
```

`POST /runs` 支持 `variables`、`items`、`outcomes`、`actsOn` 和 Trigger 引用。普通在线请求要求
调用方凭据与 requester 一致；Trigger 启动时保留配置的业务 requester，并使用 Trigger executor
凭据完成准入。普通启动带主 `actsOn` 时，以“域 + 工作流 + 业务对象”做 PostgreSQL 启动锁与
重试复用，已有单条 Run 返回原 Run，多条冲突返回 409。Case 提交或补充会在 Run 锁内持久化入后台
队列，由 Worker 异步推进；不再依赖调用方同步等待 `/tick`。

当同一个业务对象可以发起多条独立申请时，普通启动可传 `requestId`（1–128 字符）和一个业务目标。
查重范围为当前域、工作流、业务目标和请求号：同一发起人重试同一请求号返回原 Run（包括已结束的 Run），
新的请求号按当前生效版本发起。旧版已保存的首节点输入 `request_id` 也可匹配；可后续编辑的 Case
表单不作为查重依据。发起客户端应在写入 Case 前校验返回的 Run 和本次请求一致，并按 Run 状态决定是否继续。

## 环境变量

完整样例见 [`../../deploy/.env.example`](../../deploy/.env.example) 和本地 Praxis `.env`。

| 变量 | 作用 |
| --- | --- |
| `PORT` | Praxis 监听端口，默认 `18600` |
| `DATABASE_URL` | 平台主库与账本 schema |
| `ONTOMATO_BASE_URL` | Ontomato 产品入口 |
| `DATA_QUERY_BASE_URL` | 用于 `/internal/praxis/*` 后台凭据接口与 `/internal/domains/ids` 启动域对账 |
| `ONTOPRAXIS_ADMIN_TOKEN` | 域开通与后台执行主体凭据 |
| `ONTOPRAXIS_SECRET_KEY` | 域注册表敏感字段加密 |
| `ONTOMATO_DOMAIN_ID` | 本地单域模式的可选域坐标 |
| `ONTOPRAXIS_DOMAIN_REFRESH_MS` | 多实例域注册表同步间隔 |
| `ONTOMATO_LANGUAGE` / `PRAXIS_LANGUAGE` | 平台与执行面请求语言 |

不要把 `ONTOMATO_PASSWORD`、管理员默认密码或任何平台用户密码加入部署配置。

## 域开通

域创建后，Ontomato 调用内部开通接口；Praxis 启动后也会向 `data-engine` 的
`/internal/domains/ids` 拉取全部域，通过同一开通函数为尚未开账本的存量域补开 schema、
跑迁移、创建只读角色并热加载域。接口幂等：

```bash
curl -X PUT "http://127.0.0.1:18600/internal/domains/<domainId>" \
  -H "content-type: application/json" \
  -H "x-ontopraxis-admin-token: $ONTOPRAXIS_ADMIN_TOKEN" \
  -d '{}'
```

本地手工迁移：

```bash
pnpm --filter @ontomato/praxis migrate --domain <domainId>
```

删除域时，Praxis 幂等删除该域的账本 schema、控制表记录和专属只读角色。

## 存量升级说明

运行期要求 canonical Workflow v2 定义，不兼容旧结构。Trigger 存量升级由平台升级路径统一处理，
Praxis 侧不提供离线迁移脚本。

## 开发与测试

```bash
pnpm --filter @ontomato/praxis test
pnpm --filter @ontomato/praxis typecheck
pnpm --filter @ontomato/praxis start
```

本地真实整栈验收：

```bash
pnpm --filter @ontomato/praxis e2e:univ-local
pnpm --filter @ontomato/praxis e2e:local-business-workflows
pnpm --filter @ontomato/praxis e2e:local-trigger-workflows
pnpm --filter @ontomato/praxis e2e:local-mq-ingress
pnpm --filter @ontomato/praxis e2e:local-agent-workflows
pnpm --filter @ontomato/praxis e2e:local-trigger-ui
pnpm --filter @ontomato/praxis e2e:local-agent-question-ui
```

测试场景已固化为不依赖外部环境的 mock。真实本地脚本用于发布前联调，需要本地 Ontomato、PostgreSQL、
Agent Runtime 和测试 MQ broker。

## 运维注意

- 业务 `rejected` 是节点结果，不是 Run 失败；回边在同一 Run 内继续并保留历史轮次。
- 不要用 TriggerKey 末位判断业务轮次；使用事项的 `run_number`。
- 同一节点可能有多轮 NodeInstance 和 WorkItem，读取待办必须按最新轮次和 actor。
- 外部事件必须有稳定 `id`，重复投递应保持幂等。
- Agent 结构化输出不合规时不能猜测业务结论。
- 账本视图、本体类和关系必须一起维护，否则运行存在但平台查不到。
- 后台下游暂时不可用只记录本次失败；后台 worker 不得因一次轮询异常退出整个进程。
