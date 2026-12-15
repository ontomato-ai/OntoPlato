# 配置任务触发

任务触发支持定时、手动和事件三种入口。定时 Trigger 可按指令运行智能体（唯一路径：`activation.kind="application"`、`id="agents"`、`formRevision="agents-v1"`，`values` 含 `agentId` 与 `instruction`，切勿用 `agentMailbox` 创建定时智能体任务）、运行其他应用能力、启动 Workflow 或执行 Action；事件 Trigger 支持 HTTP、Kafka、RabbitMQ、ActiveMQ 和平台领域/Agent 信号。先通过 `trigger-targets` 获取当前域可用目标 ID，再读[Trigger 与 HTTP/MQ 示例](examples/trigger-ingress.md)：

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

- `trigger-create` 默认保存待审，加 `--publish` 可直接发布启用；作者以自己身份调用本人有权目标时可直接发布，指定他人作为 `executorId` 或把 HTTP 入口设为免登录时，发布需管理更改权限。
- 仅已发布、启用且未被系统暂停的定义会按时或订阅事件执行；到点/收到事件时以 `executorId`（缺省为创建人）作为 Trigger 执行身份，`activation.requester` 保留业务申请人身份。手动 `trigger-run` 按操作者自身身份执行。
- 事件 Trigger 必须使用 `source.kind="event"` + `frequency.kind="event"`；`orderingKey` 指向 CloudEvent `data`，`maxConcurrency` 限制同一 Trigger 的活跃 Run。HTTP 事件投递到 `/platform/triggers/{id}/events`，HTTP 入口可设为免登录（`access="public"` 加 `maxPerMinute`，见示例）；MQ 事件体必须是一条完整 CloudEvents 1.0 JSON。
- 修改定义用 `trigger-update <triggerId> <json>`（携带最新 `revision`）；删除用 `trigger-delete <triggerId> <revision>`。启动流程后的审批与执行进度按 `trigger-history` 中的 `executionDetails.workflowRunId` 到 Praxis 查看。
