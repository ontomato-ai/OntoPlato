# Trigger recipes for HTTP, MQ, Workflow, and Agent

Every Trigger uses `title`, `content.source`, `content.activation`, and `frequency`. Event triggers require `source.kind="event"`, an event `ingress`, and `frequency.kind="event"`.

## Scheduled Agent run (single path)

To run an agent with instructions on a schedule, always use the `application` / `agents` path (exposed as target type `agent` in the Task Triggers panel form). Do not use `agentMailbox` for scheduled agent tasks:

```json
{
  "title": "Daily 9am summary",
  "description": "Run the chosen agent on a daily schedule.",
  "executorId": "ops-admin",
  "content": {
    "source": { "kind": "schedule" },
    "activation": {
      "kind": "application",
      "id": "agents",
      "formRevision": "agents-v1",
      "values": {
        "agentId": "<agentUuid>",
        "instruction": "Summarize today's pending work items and list recommended actions."
      }
    }
  },
  "frequency": { "kind": "daily", "time": "09:00" },
  "timeZone": "Asia/Shanghai",
  "notifyEmail": null
}
```

`values.agentId` must be the UUID of an enabled agent the executor is permitted to use in the current domain. Each run produces a scheduled conversation linked from trigger run history.

## Scheduled Agent workflow

```json
{
  "title": "Daily duty scan",
  "executorId": "ops-admin",
  "content": {
    "source": { "kind": "schedule" },
    "activation": {
      "kind": "workflow",
      "id": "wf-daily-agent-scan",
      "requester": "staff01",
      "inputs": {
        "agent-scan": { "scope": "assigned-work-items" }
      }
    }
  },
  "frequency": { "kind": "daily", "time": "09:00" },
  "timeZone": "Asia/Shanghai",
  "notifyEmail": null
}
```

`executorId` is the Trigger execution identity. A first node with `executionIdentity="triggerExecutor"` runs as that identity.

## HTTP event workflow

```json
{
  "title": "Employee review request",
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
      "requester": "staff01"
    }
  },
  "frequency": { "kind": "event" },
  "notifyEmail": null
}
```

Deliver a CloudEvents 1.0 JSON body to `POST /api/data-query/platform/triggers/{triggerId}/events`. The event `id` is the idempotency key and is exposed as `variables.event.id`.

## RabbitMQ

```json
{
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
}
```

## Kafka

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

## ActiveMQ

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

## Platform events

Use `ingress.kind="platform"` with `domain.event` or `agent.signal`, then submit through the same event endpoint.

## Manual Action and AgentMailbox

Manual triggers use `source.kind="manual"`. Action activation uses `kind="action"` plus `parameters`. `agentMailbox` is reserved for direct Praxis workflow-engine pull-task / event delivery via backend API (`instruction`, `outputMode`, `timeoutMs`, `input`, `executeAs`, `onBehalfOf`) and is not exposed in the Task Triggers panel form or filters; use the `application` / `agents` recipe above for scheduled agent runs. Manual sources never fire on the clock.

## Acceptance

Verify Trigger Run `trigger`, durable Workflow Run ID in `executionDetails.workflowRunId` or compatibility `handle.workflowRunId`, `variables.event.id`, and `variables.event.data`.
