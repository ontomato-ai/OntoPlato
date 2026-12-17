# Trigger 与 HTTP、MQ、Workflow、Agent 配合

Trigger 的顶层字段是固定的：

```text
title / description / executorId
content.source
content.activation
frequency
timeZone / notifyEmail
```

`frequency.kind="event"` 只用于事件 Trigger。事件 Trigger 的 `source.kind` 必须也是 `event`。定时 Trigger 使用 `source.kind="schedule"`，不能套用事件结构。

## 定时让智能体按指令运行（唯一写法）

让单个智能体按时执行一段指令时，统一使用 `application` / `agents` 路径（在任务触发面板表单中对应目标类型「智能体」`agent`）；不要使用 `agentMailbox` 创建定时智能体任务：

```json
{
  "title": "每天九点汇总待办",
  "description": "按时调用指定智能体生成待办摘要。",
  "executorId": "ops-admin",
  "content": {
    "source": { "kind": "schedule" },
    "activation": {
      "kind": "application",
      "id": "agents",
      "formRevision": "agents-v1",
      "values": {
        "agentId": "<agentUuid>",
        "instruction": "汇总今日待处理的业务待办并给出处理建议。"
      }
    }
  },
  "frequency": { "kind": "daily", "time": "09:00" },
  "timeZone": "Asia/Shanghai",
  "notifyEmail": null
}
```

`values.agentId` 必须是当前域启用且执行人有权使用的智能体 UUID；执行结果会生成一条定时对话记录，可在任务触发运行记录中直接打开查看。

## 定时启动 Agent 工作流

```json
{
  "title": "每天扫描待办",
  "description": "Trigger 执行人作为 Agent 身份扫描待办。",
  "executorId": "ops-admin",
  "content": {
    "source": { "kind": "schedule" },
    "activation": {
      "kind": "workflow",
      "id": "wf-daily-agent-scan",
      "requester": "staff01",
      "inputs": {
        "agent-scan": { "scope": "assigned-work-items" }
      },
      "variables": { "scenario": "daily-agent-scan" }
    }
  },
  "frequency": { "kind": "daily", "time": "09:00" },
  "timeZone": "Asia/Shanghai",
  "notifyEmail": null
}
```

Workflow 中含：

```json
{
  "kind": "task",
  "id": "agent-scan",
  "performer": "agent",
  "executionIdentity": "triggerExecutor",
  "agent": {
    "id": "agent-duty-scanner",
    "instruction": "扫描 Trigger 执行人可见的待办并返回 JSON。",
    "outputMode": "json"
  }
}
```

`activation.requester` 是业务申请人；`executorId` 是 Trigger 实际执行身份。首节点用 `triggerExecutor` 时，Agent 使用 Trigger 执行人的凭据和身份。

## HTTP 事件启动 Workflow

创建 Trigger：

```json
{
  "title": "员工复核请求",
  "executorId": "ops-admin",
  "content": {
    "source": {
      "kind": "event",
      "ingress": {
        "kind": "http",
        "eventTypes": ["employee.review.requested"]
      },
      "orderingKey": "/employeeId",
      "maxConcurrency": 2
    },
    "activation": {
      "kind": "workflow",
      "id": "wf-employee-review",
      "requester": "staff01",
      "inputs": {
        "sync-employee": { "source": "http" }
      },
      "variables": { "channel": "http" }
    }
  },
  "frequency": { "kind": "event" },
  "notifyEmail": null
}
```

投递 CloudEvent：

```http
POST /api/data-query/platform/triggers/{triggerId}/events
tk: <platform-token>
Idempotency-Key: 550e8400-e29b-41d4-a716-446655440000
Content-Type: application/json
```

```json
{
  "specversion": "1.0",
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "source": "hr-system",
  "type": "employee.review.requested",
  "subject": "employee/staff01",
  "datacontenttype": "application/json",
  "data": {
    "employeeId": "staff01",
    "requestId": "HR-2026-001"
  }
}
```

运行中固定注入 `variables.event`，Action 或 Agent 可读取完整 CloudEvent。事件 ID 是幂等键；HTTP 头存在时必须与 `event.id` 相同。

## 免登录 HTTP 接口

让不登录的调用方（如其他部署上的智能体）只能启动这一个目标时，在 HTTP ingress 上设 `access="public"` 并给出每分钟上限：

```json
"ingress": {
  "kind": "http",
  "access": "public",
  "maxPerMinute": 30,
  "eventTypes": ["feedback.submitted"]
}
```

- 调用方不带 `tk` 或 `X-API-Key`，同样向上面的地址投递一条 CloudEvent；平台以 `executorId` 执行，只回 `{"id":"<runId>","status":"queued"}`，运行编号等于 CloudEvent 的 `id`。
- 超过每分钟上限返回 429 `RATE_LIMITED`，请求体超过 `ingress.maxEventKiB`（仅免登录 HTTP，默认 64 KiB，可设 1–65536 KiB）返回 413 `EVENT_TOO_LARGE`。不设 `access` 或设为 `member` 时仍要求登录令牌或 API Key。
- 设为免登录的 Trigger 发布时需要管理更改权限。执行人用专为这个入口建的成员，只授它启动目标所需的最小角色和这条 Trigger 的使用权限：匿名调用方只能控制 `data`，能做的事不超过执行人。
- 模型消耗只受每分钟上限约束，所以智能体步骤放在人工步骤（如认领）之后，不要让匿名提交直接启动智能体。

## RabbitMQ 事件

```json
{
  "content": {
    "source": {
      "kind": "event",
      "ingress": {
        "kind": "rabbitmq",
        "host": "rabbit.internal",
        "port": 5672,
        "vhost": "/",
        "username": "ontomato",
        "password": "<secret>",
        "queue": "employee-review",
        "declareQueue": true,
        "eventTypes": ["employee.review.requested"]
      },
      "orderingKey": "/employeeId",
      "maxConcurrency": 1
    },
    "activation": {
      "kind": "workflow",
      "id": "wf-employee-review",
      "requester": "staff01"
    }
  },
  "frequency": { "kind": "event" }
}
```

RabbitMQ 与 ActiveMQ 使用手动确认；只有 Trigger Run 持久化成功后消息才确认。相同 `orderingKey` 串行，不同 key 可在 `maxConcurrency` 内并行。

## Kafka 事件

```json
{
  "kind": "event",
  "ingress": {
    "kind": "kafka",
    "bootstrapServers": "kafka.internal:9092",
    "securityProtocol": "SASL_SSL",
    "saslMechanism": "PLAIN",
    "username": "ontomato",
    "password": "<secret>",
    "topic": "hr.events",
    "consumerGroup": "ontomato-employee-review",
    "eventTypes": ["employee.review.requested"]
  },
  "orderingKey": "/employeeId",
  "maxConcurrency": 4
}
```

Kafka value 必须是一条完整 CloudEvent JSON。Kafka 分区之外，Trigger 仍会按 `orderingKey` 再执行平台层的保序和并发限制。

## ActiveMQ 事件

```json
{
  "kind": "event",
  "ingress": {
    "kind": "activemq",
    "brokerUrl": "tcp://activemq.internal:61616",
    "username": "ontomato",
    "password": "<secret>",
    "queue": "employee-review",
    "eventTypes": ["employee.review.requested"]
  },
  "orderingKey": "/employeeId",
  "maxConcurrency": 2
}
```

## 平台领域事件和 Agent 信号

```json
{
  "kind": "event",
  "ingress": {
    "kind": "platform",
    "eventTypes": ["domain.event"]
  }
}
```

常见 `eventTypes`：

- `domain.event`
- `agent.signal`

两者仍使用 `/platform/triggers/{id}/events` 投递。

## 手动执行 Action

```json
{
  "title": "手动执行同步动作",
  "executorId": "ops-admin",
  "content": {
    "source": { "kind": "manual" },
    "activation": {
      "kind": "action",
      "id": "act-sync-customer",
      "parameters": { "scope": "all" }
    }
  },
  "frequency": { "kind": "daily", "time": "10:00" },
  "notifyEmail": null
}
```

`source.kind="manual"` 时不会按时钟自动点火；`trigger-run` 由点击者的身份立即执行。频率字段仍属于 Trigger v2 的必填结构，但不表示自动运行。

## 手动投递 AgentMailbox

```json
{
  "content": {
    "source": { "kind": "manual" },
    "activation": {
      "kind": "agentMailbox",
      "id": "agent-duty",
      "instruction": "读取当前员工待办并返回处理摘要。",
      "outputMode": "text",
      "timeoutMs": 90000,
      "input": { "purpose": "manual-duty-scan" },
      "executeAs": "staff01",
      "onBehalfOf": "staff01"
    }
  },
  "frequency": { "kind": "daily", "time": "10:30" }
}
```

AgentMailbox 是 Praxis 流程引擎内部的拉取式待办（仅限后端 API/流程事件投递场景，不出现在任务触发面板表单与筛选中），不会创建 Workflow Run；普通定时智能体任务请一律使用上文的 `application` / `agents` 写法。

## 验收

```bash
node <this-skill>/scripts/client.mjs trigger-create @trigger.json --publish
node <this-skill>/scripts/client.mjs trigger-get <triggerId>
node <this-skill>/scripts/client.mjs trigger-run <triggerId>
node <this-skill>/scripts/client.mjs trigger-history <triggerId>
```

事件 Trigger 额外检查：

- Trigger Run 的 `trigger` 等于 `http` / `kafka` / `rabbitmq` / `activemq` / `platform`。
- `executionDetails.workflowRunId` 或兼容的 `handle.workflowRunId` 已出现。
- Workflow Run 的 `runtimeInputs.variables.event.id` 与 CloudEvent ID 一致。
- `runtimeInputs.variables.event.data` 与业务载荷一致。
