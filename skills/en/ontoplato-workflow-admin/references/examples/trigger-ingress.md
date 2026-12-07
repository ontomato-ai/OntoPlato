# Trigger recipes for HTTP, MQ, Workflow, and Agent

Every Trigger uses `title`, `content.source`, `content.activation`, and `frequency`. Event triggers require `source.kind="event"`, an event `ingress`, and `frequency.kind="event"`.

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

Manual triggers use `source.kind="manual"`. Action activation uses `kind="action"` plus `parameters`; AgentMailbox uses `kind="agentMailbox"` plus `instruction`, `outputMode`, `timeoutMs`, `input`, `executeAs`, and `onBehalfOf`. Manual sources never fire on the clock.

## Acceptance

Verify Trigger Run `trigger`, durable Workflow Run ID in `executionDetails.workflowRunId` or compatibility `handle.workflowRunId`, `variables.event.id`, and `variables.event.data`.
