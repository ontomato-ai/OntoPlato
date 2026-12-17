# Configure task triggers

Task Triggers support schedules, manual invocation, and events. Scheduled Triggers run an agent with instructions (single path: `activation.kind="application"`, `id="agents"`, `formRevision="agents-v1"`, and `values` with `agentId` and `instruction`; never use `agentMailbox` for scheduled agent tasks), invoke other application capabilities, start Workflows, or execute Actions; event Triggers support HTTP, Kafka, RabbitMQ, ActiveMQ, and platform domain/Agent signals. Discover targets with `trigger-targets`, then read [Trigger ingress recipes](examples/trigger-ingress.md):

```bash
node <this-skill>/scripts/client.mjs trigger-targets
node <this-skill>/scripts/client.mjs trigger-create '{
  "title":"Daily 9am Inspection",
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

- `trigger-create` saves as pending review by default; add `--publish` to publish immediately. Authors acting as themselves on authorized targets may publish directly; specifying another `executorId`, or opening the HTTP ingress to callers without sign-in, requires management change permission to publish.
- Published, enabled, non-suspended Triggers fire on schedule or subscribed events. Scheduled/event invocation uses `executorId` (defaulting to creator) as the Trigger execution identity, while `activation.requester` preserves the business requester. Manual `trigger-run` uses the caller's identity.
- Event Triggers require `source.kind="event"` and `frequency.kind="event"`. `orderingKey` points into CloudEvent `data`; `maxConcurrency` limits active runs. HTTP events go to `/platform/triggers/{id}/events`, and the HTTP ingress can accept callers without sign-in (`access="public"` plus `maxPerMinute`, see the recipes); Kafka/RabbitMQ/ActiveMQ message values/bodies must be one complete CloudEvents 1.0 JSON object.
- Update via `trigger-update <triggerId> <json>` (with latest `revision`); delete via `trigger-delete <triggerId> <revision>`. Use `executionDetails.workflowRunId` from `trigger-history` to inspect the Workflow Run in Praxis.
